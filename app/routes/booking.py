import secrets

from flask import Blueprint, render_template, request, jsonify, url_for, abort
from app import db
from app.models.stadium import Stadium
from app.models.booking import Booking
from app.models.settings import Settings
from app.models.gaming_station import GamingStation
from app.models.gaming_booking import GamingBooking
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
    prefill = {'court': request.args.get('court', type=int), 'date': request.args.get('date') or ''}
    return render_template('booking/booking.html', stadiums=stadiums, settings=settings, days=days,
                           max_hours=MAX_BOOKING_HOURS, prefill=prefill,
                           prices={s.id: court_price(s, settings) for s in stadiums})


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
            status='pending',
            notes=data.get('notes', ''),
            source='website'
        )

        db.session.add(new_booking)
        db.session.commit()

        try:  # a guest booking the slot they were waiting for leaves the waitlist
            from app.services.waitlist_service import mark_booked
            mark_booked(new_booking)
        except Exception as exc:
            print('Waitlist update error:', exc)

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
    return render_template('booking/confirmation.html', booking=booking, settings=settings)


# =====================================================
# GAMING BOOKING
# =====================================================

@booking_bp.route('/gaming')
def gaming_booking_page():
    stations = GamingStation.query.filter_by(is_active=True).order_by(
        GamingStation.station_type.asc(), GamingStation.id.asc()
    ).all()
    settings = Settings.query.first()
    return render_template('booking/gaming_booking.html', stations=stations, settings=settings)


@booking_bp.route('/gaming/api/availability')
def gaming_availability():
    station_id = request.args.get('station_id', type=int)
    booking_date = request.args.get('date')
    if not station_id or not booking_date:
        return jsonify({'error': 'Missing station_id or date'}), 400

    station = GamingStation.query.get(station_id)
    if not station:
        return jsonify({'error': 'Station not found'}), 404

    settings = Settings.query.first()
    try:
        booking_date_obj = datetime.strptime(booking_date, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'error': 'Invalid date format'}), 400

    opening = int(settings.opening_hour or 12) if settings else 12
    closing = int(settings.closing_hour or 24) if settings else 24
    hours = list(range(opening, 24)) + list(range(0, closing)) if opening > closing else list(range(opening, closing))

    existing = GamingBooking.query.filter(
        GamingBooking.gaming_station_id == station_id,
        GamingBooking.date == booking_date_obj,
        GamingBooking.status.in_(['pending', 'confirmed'])
    ).all()

    booked_hours = set()
    for b in existing:
        start_h = b.start_time.hour
        for i in range(b.duration_hours):
            booked_hours.add((start_h + i) % 24)

    iraq_tz = timezone(timedelta(hours=3))
    now = datetime.now(iraq_tz)
    today = now.date()
    current_hour = now.hour

    slots = []
    for hour in hours:
        is_booked = hour in booked_hours
        is_past = (booking_date_obj == today) and (hour < current_hour)
        slots.append({
            'hour': hour,
            'time': f"{format_hour(hour)}",
            'is_booked': is_booked,
            'is_past': is_past,
            'price': int(station.price_per_hour or 0),
        })

    return jsonify(slots), 200


@booking_bp.route('/gaming/api/create', methods=['POST'])
def create_gaming_booking():
    data = request.json or {}
    required = ['station_id', 'date', 'start_hour', 'duration_hours', 'customer_name', 'customer_phone']
    for f in required:
        if f not in data or data[f] in (None, ''):
            return jsonify({'success': False, 'message': f'Missing {f}'}), 400

    try:
        station_id = int(data['station_id'])
        booking_date = datetime.strptime(data['date'], '%Y-%m-%d').date()
        start_hour = int(data['start_hour']) % 24
        duration = max(1, int(data['duration_hours']))

        if booking_date < date.today():
            return jsonify({'success': False, 'message': 'Cannot book past dates'}), 400

        station = GamingStation.query.get(station_id)
        if not station or not station.is_active:
            return jsonify({'success': False, 'message': 'Station not found'}), 404

        requested_hours = {(start_hour + i) % 24 for i in range(duration)}

        conflicts = GamingBooking.query.filter(
            GamingBooking.gaming_station_id == station_id,
            GamingBooking.date == booking_date,
            GamingBooking.status.in_(['pending', 'confirmed'])
        ).all()

        for b in conflicts:
            booked = {(b.start_time.hour + i) % 24 for i in range(b.duration_hours)}
            if requested_hours & booked:
                return jsonify({'success': False, 'message': 'Time slot already booked'}), 409

        start_dt = datetime.combine(booking_date, time(hour=start_hour))
        end_dt = start_dt + timedelta(hours=duration)
        price = float(station.price_per_hour or 0) * duration

        booking = GamingBooking(
            gaming_station_id=station_id,
            customer_name=data['customer_name'],
            customer_phone=data['customer_phone'],
            date=booking_date,
            start_time=start_dt.time(),
            end_time=end_dt.time(),
            duration_hours=duration,
            original_price=price,
            final_price=price,
            status='pending',
            notes=data.get('notes', ''),
            source='website'
        )
        db.session.add(booking)
        db.session.commit()

        safe_notify_admins(
            title="New Gaming Booking",
            message=f"{station.name} — {data['customer_name']} on {booking_date}",
            url="/admin/gaming-bookings",
            ntype="booking_created"
        )
        send_push_to_admins(
            title="New Gaming Booking",
            body=f"{station.name} — {data['customer_name']} on {booking_date}",
            url="/admin/gaming-bookings"
        )

        return jsonify({'success': True, 'booking_id': booking.id}), 201

    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@booking_bp.route('/gaming/confirmation/<int:booking_id>')
def gaming_confirmation(booking_id):
    booking = GamingBooking.query.get_or_404(booking_id)
    return render_template('booking/gaming_confirmation.html', booking=booking)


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