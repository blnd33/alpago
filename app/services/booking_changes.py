"""Guests change their own booking from the confirmation page: cancel it, ask to cancel it, or move it.

The rules, in venue time (Iraq), all set on Admin > Website > Extras:
- A booking still waiting for approval can be withdrawn at any time before it starts.
- A confirmed booking can be cancelled online until `x_guest_cancel_hours` before it starts.
  After that the guest sends a cancellation request (status `pending_cancel`) and staff decide.
- A booking can be moved to another free time (same length, any court) until `x_guest_move_hours`
  before it starts, at most `x_guest_moves` times. A paid booking (card credit or gift card) can only
  move to a time that costs the same, so the money already taken stays right.

`release_money()` is shared with the admin: whoever cancels, the lounge pre-order is cancelled and
card credit or gift card value goes back.
"""
import secrets
from datetime import datetime, timedelta
from types import SimpleNamespace

from app import db
from app.models.booking import Booking
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.services import site_extras

DAYS_AHEAD = 14                       # same window as the public booking page
MOVABLE_SOURCES = ('website', 'member')
MANAGED_STATUSES = ('pending', 'confirmed', 'pending_cancel')


class ChangeError(Exception):
    """`key` is a text key in translations_site (ws_mng_err_*)."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


# ---------------------------------------------------------------------------
# Lookup and rules
# ---------------------------------------------------------------------------
def find(booking_id, code):
    """The booking, only when the private booking code matches."""
    code = (code or '').strip().upper()
    b = db.session.get(Booking, booking_id) if booking_id else None
    if not b or not code or not b.booking_code or not secrets.compare_digest(code, b.booking_code.upper()):
        return None
    return b


def find_by_code_phone(code, phone):
    """Find my booking: the code and the last 4 digits of the phone it was made with."""
    code = ''.join((code or '').split()).upper()
    if len(code) == 6 and not code.startswith('ALP'):
        code = 'ALP-' + code          # typed without the prefix
    elif code.startswith('ALP') and not code.startswith('ALP-'):
        code = 'ALP-' + code[3:]
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    if len(code) < 6 or len(digits) < 4:
        return None
    b = Booking.query.filter(Booking.booking_code == code).first()
    if not b:
        return None
    own = ''.join(ch for ch in (b.customer_phone or '') if ch.isdigit())
    return b if own and secrets.compare_digest(own[-4:], digits[-4:]) else None


def venue_now():
    return site_extras.now().replace(tzinfo=None)


def starts_at(b):
    return datetime.combine(b.date, b.start_time) if b.date and b.start_time else None


def hours_left(b, now=None):
    start = starts_at(b)
    if not start:
        return -1
    return (start - (now or venue_now())).total_seconds() / 3600


def paid_online(b):
    """Money already taken for this booking: card credit plus gift card value."""
    paid = float(b.paid_from_credit or 0)
    try:
        from app.services import gift_service as gs
        paid += sum(p for _g, p in gs.online_paid(booking_id=b.id))
    except Exception:
        pass
    return paid


def options(b, now=None):
    """What the guest may do with this booking right now."""
    now = now or venue_now()
    out = {'cancel': False, 'request': False, 'undo': False, 'move': False, 'move_why': None,
           'cancel_hours': site_extras.number('x_guest_cancel_hours'),
           'move_hours': site_extras.number('x_guest_move_hours'),
           'moves_left': 0, 'paid': 0}
    if not site_extras.flag('x_guest_manage_on') or b.source == 'tapane' or b.status not in MANAGED_STATUSES:
        return out
    left = hours_left(b, now)
    if left <= 0:
        return out
    out['paid'] = paid_online(b)
    if b.status == 'pending':
        out['cancel'] = True
    elif b.status == 'confirmed':
        if left >= out['cancel_hours']:
            out['cancel'] = True
        else:
            out['request'] = True
    else:
        out['undo'] = True
    limit = site_extras.number('x_guest_moves')
    out['moves_left'] = max(0, limit - int(b.move_count or 0))
    if b.status in ('pending', 'confirmed'):
        if b.source not in MOVABLE_SOURCES:
            out['move_why'] = 'ws_mng_move_club'
        elif limit <= 0:
            out['move_why'] = None
        elif out['moves_left'] <= 0:
            out['move_why'] = 'ws_mng_move_used'
        elif left < out['move_hours']:
            out['move_why'] = 'ws_mng_move_late'
        else:
            out['move'] = True
    return out


# ---------------------------------------------------------------------------
# Money and slots, shared with the admin
# ---------------------------------------------------------------------------
def release_money(booking, user_id=None):
    """The booking was cancelled: cancel its lounge pre-order, give back card credit (with its free hour
    and stamp) and gift card value. Returns the card credit given back."""
    try:
        from app.services.preorder_service import cancel_for_booking
        cancel_for_booking(booking, user_id=user_id)
    except Exception as exc:
        db.session.rollback()
        print('Pre-order cancel error:', exc)
    try:
        from app.services import gift_service as gs
        if gs.give_back_online(booking_id=booking.id, reason=f'Booking {booking.code} cancelled',
                               user_id=user_id, commit=True):
            booking.notes = ((booking.notes or '') + '\nGift card value given back.').strip()[:1000]
            db.session.commit()
    except Exception as exc:
        db.session.rollback()
        print('Gift give-back error:', exc)
    if not getattr(booking, 'member_id', None):
        return 0
    try:
        from app.services.membership_service import refund_booking
        return refund_booking(booking)
    except Exception as exc:
        db.session.rollback()
        print('Card refund error:', exc)
        return 0


def _note(b, text):
    b.notes = ((b.notes or '') + '\n' + text).strip()[:1000]


def _when(b):
    from app.utils.formatting import format_clock
    court = b.stadium.name if b.stadium else 'court'
    return f'{court} {b.date:%a %d %b} {format_clock(b.start_time)}'


def _tell_admins(title, message, url):
    try:
        from app.services.notify import notify_admins
        notify_admins(title=title, message=message, url=url, ntype='booking_changed')
    except Exception as exc:
        print('Notify error:', exc)
    try:
        from app.services.push_service import send_push_to_admins
        send_push_to_admins(title=title, body=message, url=url)
    except Exception as exc:
        print('Admin push error:', exc)


def _log(action, b, details):
    try:
        from app.services.activity_service import log_activity
        log_activity(action, 'booking', b.id, title=f'Booking {b.code}', note=details)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------
def cancel(b, reason=None, now=None):
    """Cancel now when the rules allow it, else send a cancellation request.
    Returns ('cancelled', credit_back) or ('requested', 0)."""
    opts = options(b, now)
    reason = (reason or '').strip()[:200]
    why = f' Reason: {reason}' if reason else ''
    if opts['cancel']:
        was = b.status
        b.status = 'cancelled'
        b.confirmed_at = None
        b.rejection_reason = (reason or 'Cancelled by the guest')[:255]
        _note(b, f'[{venue_now():%d %b %H:%M}] Cancelled by the guest online.{why}')
        db.session.commit()
        back = release_money(b)
        try:
            from app.services.waitlist_service import on_booking_freed
            on_booking_freed(b)
        except Exception as exc:
            print('Waitlist error:', exc)
        _tell_admins('Booking cancelled by the guest',
                     f'{b.customer_name} · {b.code} · {_when(b)}' + (' (was waiting for approval)' if was == 'pending' else ''),
                     f'/admin/booking/{b.id}')
        _log('guest_cancel', b, f'{b.code} cancelled by the guest.{why}')
        return 'cancelled', back
    if opts['request']:
        b.status = 'pending_cancel'
        _note(b, f'[{venue_now():%d %b %H:%M}] The guest asked to cancel.{why}')
        db.session.commit()
        _tell_admins('Cancellation request', f'{b.customer_name} · {b.code} · {_when(b)}{why}',
                     f'/admin/booking/{b.id}')
        _log('guest_cancel_request', b, f'{b.code}: the guest asked to cancel.{why}')
        return 'requested', 0
    raise ChangeError('ws_mng_err_cannot')


def undo_request(b, now=None):
    """The guest changed their mind: keep the booking."""
    if not options(b, now)['undo']:
        raise ChangeError('ws_mng_err_cannot')
    b.status = 'confirmed'
    _note(b, f'[{venue_now():%d %b %H:%M}] The guest withdrew the cancellation request.')
    db.session.commit()
    _tell_admins('Cancellation request withdrawn', f'{b.customer_name} · {b.code} · {_when(b)}', f'/admin/booking/{b.id}')
    _log('guest_cancel_undo', b, f'{b.code}: the guest kept the booking.')


# ---------------------------------------------------------------------------
# Move
# ---------------------------------------------------------------------------
def _settings():
    return Settings.query.first()


def courts():
    return (Stadium.query.filter_by(is_active=True, show_in_booking=True)
            .order_by(Stadium.sort_order, Stadium.id).all())


def days(now=None):
    today = (now or venue_now()).date()
    return [today + timedelta(days=i) for i in range(DAYS_AHEAD)]


def _price(court, hour, hours, settings):
    from app.services.slots import court_price, quote
    return quote(hour, hours, settings, court_price(court, settings))


def free_starts(b, court, day, now=None):
    """Start hours on this court and venue day where this booking fits (it does not block itself)."""
    from app.routes.booking import build_hours_list, hours_covered
    from app.services.slots import slot_problem, slot_start
    now = now or venue_now()
    s = _settings()
    if not s or not court or day not in days(now):
        return []
    hours = max(1, int(b.duration_hours or 1))
    open_hours = build_hours_list(s.opening_hour, s.closing_hour)
    min_start = now + timedelta(hours=site_extras.number('x_guest_move_hours'))
    paid = paid_online(b) > 0
    old_price = _price(b.stadium, b.start_time.hour, hours, s)[:2] if paid and b.stadium else None
    out = []
    for h in open_hours:
        if any(x not in open_hours for x in hours_covered(h, hours)):
            continue
        start = slot_start(day, h, s)
        if start < min_start or (court.id == b.stadium_id and start == starts_at(b)):
            continue
        if slot_problem(court.id, start, hours, exclude_booking_id=b.id):
            continue
        if old_price is not None and _price(court, h, hours, s)[:2] != old_price:
            continue
        out.append(h)
    return out


def move(b, court_id, day, hour, now=None):
    """Move the booking to another free time, same length. Status and payment stay as they are."""
    from app.services.slots import slot_start
    now = now or venue_now()
    if not options(b, now)['move']:
        raise ChangeError('ws_mng_err_cannot')
    court = db.session.get(Stadium, int(court_id or 0))
    if not court or not court.is_active or not court.show_in_booking:
        raise ChangeError('ws_mng_err_court')
    hour = int(hour) % 24
    if hour not in free_starts(b, court, day, now):
        raise ChangeError('ws_mng_err_taken')
    s = _settings()
    hours = max(1, int(b.duration_hours or 1))
    start = slot_start(day, hour, s)
    old = SimpleNamespace(stadium_id=b.stadium_id, date=b.date, start_time=b.start_time, duration_hours=hours)
    before = _when(b)
    b.stadium_id = court.id
    b.date = start.date()
    b.start_time = start.time()
    b.end_time = (start + timedelta(hours=hours)).time()
    if paid_online(b) <= 0 and b.source == 'website':   # paid bookings only move to a time with the same price
        original, final, off, pct = _price(court, hour, hours, s)
        b.original_price, b.final_price, b.discount_amount, b.discount_percentage = original, final, off, pct
    b.move_count = int(b.move_count or 0) + 1
    db.session.flush()
    db.session.refresh(b)
    after = _when(b)
    _note(b, f'[{now:%d %b %H:%M}] Moved by the guest from {before} to {after}.')
    from app.models.customer_push_subscription import CustomerPushSubscription
    for sub in CustomerPushSubscription.query.filter_by(booking_id=b.id).all():   # remind again for the new time
        sub.reminder_1h_sent = False
        sub.reminder_15m_sent = False
    db.session.commit()
    try:
        from app.services.waitlist_service import on_booking_freed, mark_booked
        on_booking_freed(old)
        mark_booked(b)
    except Exception as exc:
        print('Waitlist error:', exc)
    _tell_admins('Booking moved by the guest', f'{b.customer_name} · {b.code} · {before} → {after}',
                 f'/admin/booking/{b.id}')
    _log('guest_move', b, f'{b.code} moved by the guest from {before} to {after}.')
    return b
