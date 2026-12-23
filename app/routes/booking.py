import secrets

from flask import Blueprint, render_template, request, jsonify, url_for, abort
from app import db
from app.models.stadium import Stadium
from app.models.booking import Booking
from app.models.settings import Settings
from datetime import datetime, date, time, timedelta
from datetime import timezone, timedelta
from app.services.push_service import send_push_to_admins, get_vapid_public_key
from app.models.customer_push_subscription import CustomerPushSubscription
from app.services.slots import blocked_hours, find_block, court_price
from app.utils.rate_limit import rate_limit
from app.utils.formatting import format_hour
booking_bp = Blueprint('booking', __name__)

BASE_PRICE_PER_HOUR = 40000


# -----------------------------
# Notifications Hook (SAFE)
# -----------------------------
def safe_notify_admins(
    title: str,
    message: str = "",
    url: str = "",
    ntype: str = "booking_created"
):
    try:
        from app.services.notify import notify_admins
        notify_admins(title=title, message=message, url=url, ntype=ntype)
        return True
    except ImportError:
        print("ℹ️ Notification service not installed yet.")
        return False
    except Exception as e:
        print("❌ Notification error:", e)
        return False


# -----------------------------
# Helpers
# -----------------------------
def build_hours_list(opening: int, closing: int):
    """Bookable start hours for one venue day (same rule as app.utils.hours.venue_hours)."""
    from types import SimpleNamespace
    from app.utils.hours import venue_hours
    return venue_hours(SimpleNamespace(opening_hour=opening, closing_hour=closing))


def safe_duration(duration) -> int:
    try:
        d = int(duration)
    except Exception:
        d = 1
    return 1 if d < 1 else d


def hours_covered(start_hour: int, duration: int):
    start_hour = int(start_hour) % 24
    duration = safe_duration(duration)
    return [(start_hour + i) % 24 for i in range(duration)]


def is_discount_hour(hour: int, discount_start: int, discount_end: int):
    # End hour is exclusive: 12 -> 16 discounts 12:00 until 16:00
    hour = int(hour) % 24
    ds = int(discount_start) % 24
    de = int(discount_end) % 24
    if ds == de:
        return False
    if ds < de:
        return ds <= hour < de
    return hour >= ds or hour < de


def setting_int(value, default: int):
    # 0 is a valid setting (0% = no discount, 0 = midnight), only None falls back
    return default if value is None else int(value)


def booking_record_slots(booking: Booking):
    if not booking.start_time:
        return []
    start_dt = datetime.combine(booking.date, booking.start_time)
    duration = safe_duration(booking.duration_hours or 1)
    slots = []
    for i in range(duration):
        slot_dt = start_dt + timedelta(hours=i)
        slots.append((slot_dt.date(), slot_dt.hour))
    return slots


def get_midnight_save_date(booking_date_obj, start_hour: int, settings=None):
    if settings is None:
        settings = Settings.query.first()
    opening_hour = int(settings.opening_hour or 12) if settings else 12
    closing_hour = int(settings.closing_hour or 4) if settings else 4
    if opening_hour > closing_hour and int(start_hour) < closing_hour:
        return booking_date_obj + timedelta(days=1)
    return booking_date_obj


def get_blocking_bookings(stadium_id: int, booking_date_obj):
    return Booking.query.filter(
        Booking.stadium_id == stadium_id,
        Booking.date.in_([
            booking_date_obj - timedelta(days=1),
            booking_date_obj,
        ]),
        Booking.status.in_(["pending", "confirmed", "pending_cancel"])
    ).all()


# -----------------------------
# Pages
# -----------------------------
BOOKING_DAYS_AHEAD = 14
MAX_BOOKING_HOURS = 3


@booking_bp.route('/')
def booking_page():
    stadiums = Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()
    settings = Settings.query.first()
    today = datetime.now(timezone(timedelta(hours=3))).date()   # venue time (Iraq)
    days = [today + timedelta(days=i) for i in range(BOOKING_DAYS_AHEAD)]
    prefill = {'court': request.args.get('court', type=int), 'date': request.args.get('date') or '',
               'hour': request.args.get('hour', type=int)}
    from app.services import preorder_service, site_extras
    return render_template('booking/booking.html', stadiums=stadiums, settings=settings, days=days,
                           max_hours=MAX_BOOKING_HOURS, prefill=prefill,
                           lounge=preorder_service.menu(), happy=site_extras.happy_hour(settings),
                           prices={s.id: court_price(s, settings) for s in stadiums},
                           card_pay=bool(settings and settings.module_on('members') and settings.member_online_booking),
                           gift_pay=site_extras.flag('x_gifts_on'),
                           week_on=site_extras.flag('x_week_on'),
                           manage_on=site_extras.flag('x_guest_manage_on'),
                           me=_guest_prefill(), mine_on=site_extras.flag('x_guest_history_on'))


def _guest_prefill():
    from app.services import guest_history
    try:
        return guest_history.prefill()
    except Exception:
        return {}


@booking_bp.route('/week')
def week():
    """The week at a glance: free courts for every open hour of the next 7 (or the 7 after) days."""
    from app.services import site_extras
    if not site_extras.flag('x_week_on'):
        abort(404)
    settings = Settings.query.first()
    offset = 7 if request.args.get('next') == '1' else 0
    grid = week_grid(settings, site_extras.now().replace(tzinfo=None), offset)
    return render_template('booking/week.html', grid=grid, offset=offset)


def week_grid(settings, now, offset=0):
    """{'days': [...], 'hours': [...], 'cells': {(day, hour): {'free': n, 'court': id or None, 'past': bool}}, 'total': n}.
    One query for bookings and one for closures, then everything is worked out in memory."""
    from app.models.court_block import blocks_between
    from app.services.slots import ACTIVE_BOOKING_STATUSES, booking_span, slot_start
    from app.utils.hours import venue_hours
    courts = Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()
    today = now.date()
    days = [today + timedelta(days=offset + i) for i in range(7)]
    days = [d for d in days if d <= today + timedelta(days=BOOKING_DAYS_AHEAD - 1)]
    hours = venue_hours(settings)
    cells = {}
    if not courts or not days:
        return {'days': days, 'hours': hours, 'cells': cells, 'total': len(courts)}
    first = slot_start(days[0], hours[0], settings)
    last = slot_start(days[-1], hours[-1], settings) + timedelta(hours=1)
    taken = set()
    for b in Booking.query.filter(Booking.date.between(first.date() - timedelta(days=1), last.date()),
                                  Booking.status.in_(ACTIVE_BOOKING_STATUSES)).all():
        if not b.start_time:
            continue
        start, end = booking_span(b)
        while start < end:
            taken.add((b.stadium_id, start))
            start += timedelta(hours=1)
    blocks = blocks_between(first, last)
    now_hour = now.replace(minute=0, second=0, microsecond=0)
    for d in days:
        for h in hours:
            at = slot_start(d, h, settings)
            free = [c for c in courts if (c.id, at) not in taken and not any(bl.covers(c.id, at, 1) for bl in blocks)]
            cells[(d, h)] = {'free': len(free), 'court': free[0].id if free else None, 'past': at < now_hour}
    return {'days': days, 'hours': hours, 'cells': cells, 'total': len(courts)}


# -----------------------------
# API: Pending count
# -----------------------------
@booking_bp.route('/api/pending-count', methods=['GET'])
def pending_count():
    count = Booking.query.filter_by(status='pending').count()
    return jsonify({'pending': count}), 200


# -----------------------------
# API: Availability
# -----------------------------
@booking_bp.route('/api/availability', methods=['GET'])
def get_availability():
    stadium_id = request.args.get('stadium_id', type=int)
    booking_date = request.args.get('date')
    if not stadium_id or not booking_date:
        return jsonify({'error': 'Missing stadium_id or date'}), 400
    return get_availability_slots(stadium_id, booking_date)


@booking_bp.route('/api/get-slots/<int:stadium_id>/<booking_date>', methods=['GET'])
def get_slots(stadium_id, booking_date):
    return get_availability_slots(stadium_id, booking_date)


def get_availability_slots(stadium_id, booking_date):
    settings = Settings.query.first()
    if not settings:
        return jsonify({'error': 'Settings not configured'}), 500

    try:
        booking_date_obj = datetime.strptime(booking_date, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'error': 'Invalid date format'}), 400

    stadium = Stadium.query.get(stadium_id)
    if not stadium:
        return jsonify({'error': 'Stadium not found'}), 404

    opening = setting_int(settings.opening_hour, 12)
    closing = setting_int(settings.closing_hour, 4)
    discount_start = setting_int(settings.discount_start_hour, 12)
    discount_end = setting_int(settings.discount_end_hour, 16)
    discount_percentage = setting_int(settings.discount_percentage, 0)
    price_per_hour = court_price(stadium, settings)  # same price the POS and member bookings use

    hours = build_hours_list(opening, closing)

    hour_to_save_date = {}
    for h in hours:
        hour_to_save_date[h] = get_midnight_save_date(booking_date_obj, h, settings)

    all_save_dates = set(hour_to_save_date.values())
    all_save_dates.add(booking_date_obj - timedelta(days=1))

    existing_bookings = Booking.query.filter(
        Booking.stadium_id == stadium_id,
        Booking.date.in_(list(all_save_dates)),
        Booking.status.in_(["pending", "confirmed", "pending_cancel"])
    ).all()

    confirmed_slots = set()
    pending_slots = set()
    pending_cancel_slots = set()

    for b in existing_bookings:
        for slot_date, slot_hour in booking_record_slots(b):
            key = (slot_date, slot_hour)
            if b.status == 'confirmed':
                confirmed_slots.add(key)
            elif b.status == 'pending':
                pending_slots.add(key)
            elif b.status == 'pending_cancel':
                pending_cancel_slots.add(key)


    # Court closures (maintenance, events, tournaments) for this venue day
    day_starts = [datetime.combine(hour_to_save_date[h], time(hour=h)) for h in hours]
    closed = blocked_hours(stadium_id, min(day_starts), max(day_starts) + timedelta(hours=1)) if day_starts else {}

    iraq_tz = timezone(timedelta(hours=3))
    now = datetime.now(iraq_tz)
    today = now.date()
    current_hour = now.hour

    slots = []
    for hour in hours:
        real_date = hour_to_save_date[hour]
        key = (real_date, hour)
        block = closed.get(datetime.combine(real_date, time(hour=hour)))

        is_booked = key in confirmed_slots
        is_pending = key in pending_slots
        is_pending_cancel = key in pending_cancel_slots
        is_disc = discount_percentage > 0 and is_discount_hour(hour, discount_start, discount_end)

        # ✅ FIXED: past = strictly less than current hour
        # At 09:30 → hours 0–8 are past, hour 9 onwards is available
        # For after-midnight hours (00:00–closing), they belong to tonight, never past
        opening = setting_int(settings.opening_hour, 12)
        closing = setting_int(settings.closing_hour, 4)
        is_after_midnight_hour = (opening > closing) and (hour < closing)
        is_past = (booking_date_obj == today) and (hour < current_hour) and (not is_after_midnight_hour)

        slot_price = price_per_hour
        if is_disc:
            slot_price = int(round(price_per_hour * (1 - discount_percentage / 100)))

        slots.append({
            'hour': hour,
            'time': f"{format_hour(hour)}",
            # A closed court hour is unavailable exactly like a booked one.
            'is_booked': is_booked or block is not None,
            'is_blocked': block is not None,
            'block_reason': (block.reason or 'Closed') if block else None,
            # Taken (not closed) hours can be waitlisted.
            'can_waitlist': (is_booked or is_pending or is_pending_cancel) and block is None,
            'is_pending': is_pending,
            'is_pending_cancel': is_pending_cancel,
            'is_discount': is_disc,
            'is_past': is_past,
            'discount_percentage': discount_percentage if is_disc else 0,
            'price': slot_price
        })

    return jsonify(slots), 200


# -----------------------------
# API: Check availability
# -----------------------------
@booking_bp.route('/api/check-availability', methods=['POST'])
def check_availability():
    data = request.json or {}

    stadium_id = data.get('stadium_id')
    booking_date = data.get('date')
    start_hour = data.get('start_hour')
    duration = safe_duration(data.get('duration_hours', 1))

    if not stadium_id or not booking_date or start_hour is None:
        return jsonify({'available': False, 'message': 'Missing fields'}), 400

    try:
        stadium_id = int(stadium_id)
        booking_date_obj = datetime.strptime(booking_date, '%Y-%m-%d').date()
        start_hour = int(start_hour) % 24
    except ValueError:
        return jsonify({'available': False, 'message': 'Invalid input'}), 400

    settings = Settings.query.first()
    save_date = get_midnight_save_date(booking_date_obj, start_hour, settings)

    now = datetime.now()
    today = date.today()

    if save_date < today:
        return jsonify({'available': False, 'message': 'Cannot book past dates'}), 400

    # ✅ FIXED: block only if strictly before current hour
    if save_date == today and start_hour < now.hour:
        return jsonify({'available': False, 'message': 'Cannot book a time that has already passed'}), 400

    requested_start_dt = datetime.combine(save_date, time(hour=start_hour, minute=0))
    block = find_block(stadium_id, requested_start_dt, duration)
    if block:
        return jsonify({'available': False, 'closed': True,
                        'message': f'This court is closed at that time ({block.reason or "maintenance"}).'}), 409

    requested_slots = set()
    for i in range(duration):
        slot_dt = requested_start_dt + timedelta(hours=i)
        requested_slots.add((slot_dt.date(), slot_dt.hour))

    conflicts = get_blocking_bookings(stadium_id, save_date)
    for b in conflicts:
        if requested_slots.intersection(set(booking_record_slots(b))):
            return jsonify({'available': False, 'can_waitlist': True, 'message': 'Time slot already booked'}), 409

    return jsonify({'available': True, 'message': 'Slot is available'}), 200


# -----------------------------
# API: Create booking
# -----------------------------
def _lang():
    from flask import session
    return session.get('lang', 'en')


def _site_msg(key):
    from flask import session
    from app.services import site_content
    from app.translations import get_translation
    lang = session.get('lang', 'en')
    return site_content.text(key, lang) or get_translation(key, lang)


def _preorder_error(exc):
    parts = str(exc).split('|')
    msg = _site_msg(parts[0])
    if len(parts) == 3:
        msg = msg.replace('{name}', parts[1]).replace('{n}', parts[2])
    return jsonify({'success': False, 'message': msg}), 400


def _attach_preorder(booking, pre, member=None, gift=None):
    """Save the lounge pre-order for a booking that is already saved; never undoes the booking."""
    if not pre or not pre[0]:
        return None
    from app.services import preorder_service
    try:
        order = preorder_service.create(booking, *pre, member=member, gift=gift)
    except Exception as exc:
        db.session.rollback()
        print('Lounge pre-order error:', exc)
        return None
    safe_notify_admins(title='Lounge pre-order with a booking',
                       message=f'{booking.customer_name} · {booking.code} · {int(order.total_price or 0):,} IQD',
                       url=f'/admin/order/{order.id}', ntype='order_created')
    return order


def _book_with_card_credit(data, stadium, day, start_hour, duration):
    """Website booking paid now from the membership card (Card ID + PIN): confirmed at once, credit taken."""
    from app.services import membership_service as ms
    from app.services.card_auth import check_card
    member, err = check_card(data.get('card_number'), data.get('card_pin'), request.remote_addr)
    if err:
        return jsonify({'success': False, 'message': _site_msg(err)}), 400
    from app.services import preorder_service
    try:
        pre = preorder_service.quote(data.get('items') or [], member, lang=_lang())
    except preorder_service.PreorderError as exc:
        return _preorder_error(exc)
    q = ms.booking_quote(member, stadium, start_hour, duration)
    need = q['total'] + pre[3]            # the court and the lounge pre-order, both from the card
    if need > float(member.balance or 0) + 0.005:
        return jsonify({'success': False, 'message': _site_msg('ws_card_err_credit')
                        .replace('{balance}', f"{int(member.balance or 0):,} IQD").replace('{total}', f"{int(need):,} IQD")}), 400
    try:
        booking = ms.book_with_card(member, stadium, day, start_hour, duration, pin=data.get('card_pin'),
                                    notes=(data.get('notes') or '')[:300])
    except ms.CardError as exc:
        db.session.rollback()
        msg = str(exc)
        return jsonify({'success': False, 'message': msg}), 409 if 'already booked' in msg else 400
    try:
        from app.services.waitlist_service import mark_booked
        mark_booked(booking)
    except Exception as exc:
        print('Waitlist update error:', exc)
    _attach_preorder(booking, pre, member=member)
    safe_notify_admins(title='Court booked with card credit',
                       message=f'{member.name} · {booking.code} · {int(booking.final_price or 0):,} IQD',
                       url=f'/admin/booking/{booking.id}', ntype='booking_created')
    return jsonify({
        'success': True, 'status': 'confirmed', 'paid': int(booking.final_price or 0),
        'booking_id': booking.id, 'booking_code': booking.booking_code,
        'confirmation_url': url_for('booking.confirmation', booking_id=booking.id, code=booking.booking_code),
    }), 201


@booking_bp.route('/api/create-booking', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='court_booking')
def create_booking():
    data = request.json or {}
    settings = Settings.query.first()

    if not settings:
        return jsonify({'success': False, 'message': 'Settings not configured'}), 500

    required_fields = ['stadium_id', 'date', 'start_hour', 'duration_hours', 'customer_name', 'customer_phone']
    for field in required_fields:
        if field not in data or data[field] in (None, ''):
            return jsonify({'success': False, 'message': f'Missing {field}'}), 400

    try:
        stadium_id = int(data['stadium_id'])
        booking_date = datetime.strptime(data['date'], '%Y-%m-%d').date()
        start_hour = int(data['start_hour']) % 24
        duration = safe_duration(data.get('duration_hours', 1))

        save_date = get_midnight_save_date(booking_date, start_hour, settings)

        now = datetime.now()
        today = date.today()

        if save_date < today:
            return jsonify({'success': False, 'message': 'Cannot book past dates'}), 400

        # ✅ FIXED: block only if strictly before current hour
        if save_date == today and start_hour < now.hour:
            return jsonify({'success': False, 'message': 'Cannot book a time that has already passed'}), 400

        stadium = Stadium.query.get(stadium_id)
        if not stadium or not stadium.is_active or not stadium.show_in_booking:
            return jsonify({'success': False, 'message': 'Stadium not found'}), 404

        open_hours = set(build_hours_list(settings.opening_hour, settings.closing_hour))
        if any(h not in open_hours for h in hours_covered(start_hour, duration)):
            return jsonify({'success': False, 'message': 'The venue is closed at that time'}), 400

        if data.get('payment') == 'card':
            return _book_with_card_credit(data, stadium, booking_date, start_hour, duration)
        gift = None
        if data.get('payment') == 'gift':   # paid now from a gift card: it must cover the court and any drinks
            from app.services import gift_service as gs
            gift, err = gs.check_online(data.get('gift_code'), request.remote_addr)
            if err:
                return jsonify({'success': False, 'message': _site_msg(err)}), 400

        from app.services import preorder_service
        try:
            pre = preorder_service.quote(data.get('items') or [], None, lang=_lang())
        except preorder_service.PreorderError as exc:
            return _preorder_error(exc)

        requested_start_dt = datetime.combine(save_date, time(hour=start_hour, minute=0))
        block = find_block(stadium_id, requested_start_dt, duration)
        if block:
            return jsonify({'success': False, 'closed': True,
                            'message': f'This court is closed at that time ({block.reason or "maintenance"}).'}), 409

        requested_slots = set()
        for i in range(duration):
            slot_dt = requested_start_dt + timedelta(hours=i)
            requested_slots.add((slot_dt.date(), slot_dt.hour))

        conflicts = get_blocking_bookings(stadium_id, save_date)
        for b in conflicts:
            if requested_slots.intersection(set(booking_record_slots(b))):
                return jsonify({'success': False, 'can_waitlist': True, 'message': 'Time slot already booked'}), 409

        start_dt = requested_start_dt
        end_dt = start_dt + timedelta(hours=duration)

        price_per_hour = court_price(stadium, settings)
        discount_percentage = setting_int(settings.discount_percentage, 0)
        discount_start = setting_int(settings.discount_start_hour, 12)
        discount_end = setting_int(settings.discount_end_hour, 16)

        original_price = price_per_hour * duration
        final_price = 0.0
        discounted_hours = 0

        for h in hours_covered(start_hour, duration):
            if is_discount_hour(h, discount_start, discount_end):
                discounted_hours += 1
                final_price += price_per_hour * (1 - discount_percentage / 100)
            else:
                final_price += price_per_hour

        final_price = int(round(final_price))
        discount_amount = int(round(original_price - final_price))
        applied_discount = discount_percentage if discounted_hours > 0 else 0

        if gift is not None and final_price + pre[3] > float(gift.balance or 0) + 0.005:
            return jsonify({'success': False, 'message': _site_msg('ws_gift_err_short')
                            .replace('{balance}', f"{int(gift.balance or 0):,} IQD")
                            .replace('{total}', f"{int(final_price + pre[3]):,} IQD")}), 400

        new_booking = Booking(
            stadium_id=stadium_id,
            customer_name=data['customer_name'],
            customer_phone=data['customer_phone'],
            customer_email=data.get('customer_email', ''),
            date=save_date,
            start_time=start_dt.time(),
            end_time=end_dt.time(),
            duration_hours=duration,
            original_price=original_price,
            discount_percentage=applied_discount,
            discount_amount=discount_amount,
            final_price=final_price,
            status='confirmed' if gift is not None else 'pending',
            notes=((f'Paid with gift card {gift.number}. Do not charge the court at the club.\n' if gift is not None else '')
                   + (data.get('notes') or ''))[:1000],
            source='website'
        )
        if gift is not None:
            new_booking.confirmed_at = datetime.utcnow()

        db.session.add(new_booking)
        if gift is not None and final_price > 0:
            db.session.flush()
            try:   # taken in the same commit as the booking: both happen or neither does
                gs.pay_online(gift, final_price, f'Court booking {new_booking.code} · {stadium.name} '
                              f'{save_date:%d %b} {format_hour(start_hour)}', booking_id=new_booking.id)
            except gs.GiftError:
                db.session.rollback()
                return jsonify({'success': False, 'message': _site_msg('ws_gift_err_short')
                                .replace('{balance}', f"{int(gift.balance or 0):,} IQD")
                                .replace('{total}', f"{int(final_price + pre[3]):,} IQD")}), 400
        db.session.commit()

        try:  # a guest booking the slot they were waiting for leaves the waitlist
            from app.services.waitlist_service import mark_booked
            mark_booked(new_booking)
        except Exception as exc:
            print('Waitlist update error:', exc)
        _attach_preorder(new_booking, pre, gift=gift)

        if gift is not None:
            safe_notify_admins(title='Court booked with a gift card',
                               message=f'{new_booking.customer_name} · {new_booking.code} · {gift.number} · '
                                       f'{int(final_price):,} IQD', url=f'/admin/booking/{new_booking.id}',
                               ntype='booking_created')
            return jsonify({
                'success': True, 'status': 'confirmed', 'paid': int(final_price),
                'booking_id': new_booking.id, 'booking_code': new_booking.booking_code,
                'confirmation_url': url_for('booking.confirmation', booking_id=new_booking.id, code=new_booking.booking_code),
            }), 201

        safe_notify_admins(
            title="New booking request",
            message=f"Booking #{new_booking.id} is pending approval",
            url=f"/admin/booking/{new_booking.id}",
            ntype="booking_created"
        )
        send_push_to_admins(
            title="New Court Booking",
            body=f"{data.get('customer_name','Customer')} — {new_booking.date}",
            url=f"/admin/pending-bookings"
        )

        return jsonify({
            'success': True,
            'message': 'تم استلام حجزك بنجاح! سيتواصل معك فريقنا قريباً للتأكيد',
            'message_en': 'Your booking has been received! Our team will contact you shortly to confirm.',
            'message_ku': 'حجزا تە هاتە وەرگرتن! تیما مە دێ ب زوویی پەیوەندیێ ب تە کەت بۆ پشتڕاستکرنێ.',
            'booking_id': new_booking.id,
            'booking_code': new_booking.booking_code,
            'confirmation_url': url_for('booking.confirmation', booking_id=new_booking.id, code=new_booking.booking_code),
            'status': 'pending'
        }), 201

    except Exception as e:
        db.session.rollback()
        print(f"Booking error: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500


# -----------------------------
# Confirmation page
# -----------------------------
@booking_bp.route('/confirmation/<int:booking_id>')
def confirmation(booking_id):
    # The private booking code must match, so guests can't page through other people's bookings by number.
    booking = Booking.query.get(booking_id)
    code = (request.args.get('code') or '').strip()
    if not booking or not code or not booking.booking_code or not secrets.compare_digest(code, booking.booking_code):
        abort(404)
    settings = Settings.query.first()
    from app.models.order import Order
    preorder = Order.query.filter(Order.booking_id == booking.id, Order.status != 'cancelled').first()
    from app.services import gift_service as gs
    from app.services import booking_changes as bc
    manage = bc.options(booking)
    done = request.args.get('done')
    err = request.args.get('err') or ''
    return render_template('booking/confirmation.html', booking=booking, settings=settings, preorder=preorder,
                           again=next_week_slot(booking, settings), gift_paid=gs.online_paid(booking_id=booking.id),
                           manage=manage, done=done if done in ('cancelled', 'requested', 'kept', 'moved') else None,
                           err=err if err.startswith('ws_mng_err_') and err.replace('_', '').isalnum() else None,
                           move_courts=bc.courts() if manage['move'] else [],
                           move_days=bc.days() if manage['move'] else [])


def next_week_slot(booking, settings):
    """Rebook in one tap: the same venue day next week, same start and length, on the same court
    if it is free, else the first free court. None when it is not free, too far ahead, or switched off."""
    from app.services import site_extras
    from app.services.slots import slot_problem, slot_start
    if not site_extras.flag('x_rebook_on') or booking.status not in ('pending', 'confirmed', 'completed'):
        return None
    if not booking.start_time or not booking.stadium_id:
        return None
    day = (booking.display_date or booking.date) + timedelta(days=7)
    hour, hours = booking.start_time.hour, max(1, int(booking.duration_hours or 1))
    today = site_extras.now().date()
    if day < today or day > today + timedelta(days=BOOKING_DAYS_AHEAD - 1):
        return None
    open_hours = set(build_hours_list(settings.opening_hour, settings.closing_hour)) if settings else set()
    if any(h not in open_hours for h in hours_covered(hour, hours)):
        return None
    begin = slot_start(day, hour, settings)
    courts = [booking.stadium] + [c for c in Stadium.query.filter_by(is_active=True, show_in_booking=True)
                                  .order_by(Stadium.sort_order, Stadium.id).all() if c.id != booking.stadium_id]
    for court in courts:
        if court and court.is_active and court.show_in_booking and not slot_problem(court.id, begin, hours):
            return {'day': day, 'hour': hour, 'hours': hours, 'court': court, 'same_court': court.id == booking.stadium_id}
    return None


# ─── My bookings: the guest's own history, remembered on this browser ─────────

@booking_bp.after_request
def _remember_guest(resp):
    """Remember the guest once they have shown they own a booking: they just booked on this browser,
    or opened one of their private booking links."""
    try:
        from app.services import guest_history
        if not guest_history.on() or resp.status_code not in (200, 201):
            return resp
        b = None
        if request.endpoint == 'booking.create_booking' and resp.is_json:
            bid = (resp.get_json(silent=True) or {}).get('booking_id')
            b = Booking.query.get(bid) if bid else None
        elif request.endpoint == 'booking.confirmation':
            b = Booking.query.get(request.view_args.get('booking_id'))
        if b and b.customer_phone:
            current = guest_history.current()
            if not current or current['phone'] != guest_history.phone_key(b.customer_phone):
                guest_history.remember(resp, b.customer_phone, b.customer_name)
    except Exception as exc:
        print('Remember guest error:', exc)
    return resp


@booking_bp.route('/mine', methods=['GET', 'POST'])
@rate_limit(limit=60, per_seconds=600, scope='booking_mine')
def my_bookings():
    """Every booking made with the remembered phone. Not remembered yet: a booking code and the last
    4 digits of its phone prove it is theirs, and this browser remembers them from then on."""
    from flask import make_response, redirect
    from app.services import booking_changes as bc
    from app.services import guest_history
    if not guest_history.on():
        abort(404)
    error = False
    if request.method == 'POST':
        b = bc.find_by_code_phone(request.form.get('code'), request.form.get('phone'))
        if b:
            return _private(guest_history.remember(redirect(url_for('booking.my_bookings')), b.customer_phone, b.customer_name))
        error = True
    me = guest_history.current()
    data = guest_history.history(me['phone']) if me else None
    if data is not None and not (data['upcoming'] or data['past'] or data['sessions_upcoming'] or data['sessions_past']):
        data = None   # remembered, but every booking has since been removed: ask again
    html = render_template('booking/mine.html', data=data, error=error,
                           code=(request.form.get('code') or '')[:16], manage_on=bc.site_extras.flag('x_guest_manage_on'))
    return _private(make_response(html))


@booking_bp.route('/mine/forget', methods=['POST'])
def my_bookings_forget():
    from flask import redirect
    from app.services import guest_history
    return _private(guest_history.forget(redirect(url_for('booking.my_bookings', forgot=1))))


# ─── Customer Push Notification Routes ────────────────────────────────────────

@booking_bp.route('/push/vapid-key')
def customer_vapid_key():
    try:
        return jsonify({'success': True, 'key': get_vapid_public_key()})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@booking_bp.route('/push/subscribe', methods=['POST'])
def customer_push_subscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    p256dh = data.get('p256dh')
    auth = data.get('auth')
    booking_id = data.get('booking_id')
    gaming_booking_id = data.get('gaming_booking_id')
    customer_name = data.get('customer_name', '')

    if not (endpoint and p256dh and auth):
        return jsonify({'success': False, 'error': 'Missing fields'}), 400
    if not booking_id and not gaming_booking_id:
        return jsonify({'success': False, 'error': 'No booking reference'}), 400

    existing = CustomerPushSubscription.query.filter_by(endpoint=endpoint).first()
    if existing:
        existing.p256dh = p256dh
        existing.auth = auth
        if booking_id:
            existing.booking_id = booking_id
        if gaming_booking_id:
            existing.gaming_booking_id = gaming_booking_id
        existing.customer_name = customer_name
    else:
        sub = CustomerPushSubscription(
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            booking_id=booking_id if booking_id else None,
            gaming_booking_id=gaming_booking_id if gaming_booking_id else None,
            customer_name=customer_name
        )
        db.session.add(sub)
    db.session.commit()
    return jsonify({'success': True})

# -----------------------------
# Guests change their own booking (cancel, ask to cancel, move)
# -----------------------------
def _managed(booking_id):
    from app.services import booking_changes as bc
    b = bc.find(booking_id, request.values.get('code'))
    if not b:
        abort(404)
    return b


def _back(b, done=None, err=None):
    from flask import redirect
    args = {'booking_id': b.id, 'code': b.booking_code}
    if done:
        args['done'] = done
    url = url_for('booking.confirmation', **args)
    if err:
        url += ('&' if '?' in url else '?') + 'err=' + err
    return redirect(url + '#manage')


def _private(resp):
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


@booking_bp.route('/manage/<int:booking_id>/cancel', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='booking_manage')
def manage_cancel(booking_id):
    from app.services import booking_changes as bc
    b = _managed(booking_id)
    try:
        done, _back_credit = bc.cancel(b, request.form.get('reason'))
    except bc.ChangeError as exc:
        return _back(b, err=exc.key)
    return _back(b, done)


@booking_bp.route('/manage/<int:booking_id>/keep', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='booking_manage')
def manage_keep(booking_id):
    from app.services import booking_changes as bc
    b = _managed(booking_id)
    try:
        bc.undo_request(b)
    except bc.ChangeError as exc:
        return _back(b, err=exc.key)
    return _back(b, 'kept')


@booking_bp.route('/manage/<int:booking_id>/times')
@rate_limit(limit=60, per_seconds=600, scope='booking_manage_times')
def manage_times(booking_id):
    """Free start hours for this booking on one court and venue day (JSON for the move form)."""
    from app.services import booking_changes as bc
    from app.utils.formatting import format_hour
    b = _managed(booking_id)
    court = db.session.get(Stadium, request.args.get('court', type=int) or 0)
    try:
        day = datetime.strptime(request.args.get('day') or '', '%Y-%m-%d').date()
    except ValueError:
        return _private(jsonify({'hours': []}))
    if not bc.options(b)['move'] or not court or not court.is_active or not court.show_in_booking:
        return _private(jsonify({'hours': []}))
    settings = Settings.query.first()
    hours = max(1, int(b.duration_hours or 1))
    out = []
    for h in bc.free_starts(b, court, day):
        price = bc._price(court, h, hours, settings)[1]
        out.append({'hour': h, 'label': format_hour(h), 'until': format_hour((h + hours) % 24), 'price': int(price)})
    return _private(jsonify({'hours': out}))


@booking_bp.route('/manage/<int:booking_id>/move', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='booking_manage')
def manage_move(booking_id):
    from app.services import booking_changes as bc
    b = _managed(booking_id)
    try:
        day = datetime.strptime(request.form.get('day') or '', '%Y-%m-%d').date()
        hour = int(request.form.get('hour'))
    except (TypeError, ValueError):
        return _back(b, err='ws_mng_err_taken')
    try:
        bc.move(b, request.form.get('court'), day, hour)
    except bc.ChangeError as exc:
        return _back(b, err=exc.key)
    return _back(b, 'moved')


@booking_bp.route('/find', methods=['GET', 'POST'])
@rate_limit(limit=20, per_seconds=600, scope='booking_find')
def find_booking():
    """Lost the link? The booking code and the last 4 digits of the phone open it again."""
    from flask import redirect
    from app.services import booking_changes as bc
    error = False
    if request.method == 'POST':
        b = bc.find_by_code_phone(request.form.get('code'), request.form.get('phone'))
        if b:
            return redirect(url_for('booking.confirmation', booking_id=b.id, code=b.booking_code) + '#manage')
        error = True
    from app.services import site_extras as _sx
    resp = render_template('booking/find.html', error=error, code=(request.form.get('code') or '')[:16],
                           mine_on=_sx.flag('x_guest_history_on'))
    from flask import make_response
    return _private(make_response(resp))
