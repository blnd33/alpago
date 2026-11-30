"""One place that answers "can this court be used at this time?".

Used by the public booking API, recurring bookings, the waitlist and tournaments.
All times are naive local venue time, like the rest of the app.

Venue day vs. stored date: when the venue closes after midnight, a guest who picks
"Friday 00:00" means the night of Friday, which is stored on Saturday's date.
`slot_start(day, hour)` turns a venue day + hour into the real datetime.
"""
from datetime import datetime, time, timedelta

from app.models.booking import Booking
from app.models.court_block import blocks_between, find_block
from app.utils.hours import is_after_midnight_hour

ACTIVE_BOOKING_STATUSES = ('pending', 'confirmed', 'pending_cancel')
FALLBACK_PRICE = 40000


def slot_start(day, hour, settings):
    """Venue day + start hour -> the real datetime the slot starts."""
    hour = int(hour) % 24
    real_day = day + timedelta(days=1) if is_after_midnight_hour(hour, settings) else day
    return datetime.combine(real_day, time(hour=hour))


def booking_span(booking):
    start = datetime.combine(booking.date, booking.start_time)
    return start, start + timedelta(hours=max(1, int(booking.duration_hours or 1)))


def conflicting_booking(stadium_id, start_dt, hours, exclude_id=None):
    """An active booking on the court that overlaps [start_dt, start_dt + hours)."""
    end_dt = start_dt + timedelta(hours=max(1, int(hours or 1)))
    q = Booking.query.filter(
        Booking.stadium_id == int(stadium_id),
        Booking.date.between(start_dt.date() - timedelta(days=1), end_dt.date()),
        Booking.status.in_(ACTIVE_BOOKING_STATUSES),
    )
    if exclude_id:
        q = q.filter(Booking.id != exclude_id)
    for b in q.all():
        if not b.start_time:
            continue
        b_start, b_end = booking_span(b)
        if b_start < end_dt and start_dt < b_end:
            return b
    return None


def slot_problem(stadium_id, start_dt, hours, exclude_booking_id=None):
    """None when the court is free, else ('closed', CourtBlock) or ('booked', Booking)."""
    block = find_block(stadium_id, start_dt, hours)
    if block:
        return 'closed', block
    booking = conflicting_booking(stadium_id, start_dt, hours, exclude_id=exclude_booking_id)
    if booking:
        return 'booked', booking
    return None


def blocked_hours(stadium_id, start_dt, end_dt):
    """{datetime-of-hour: CourtBlock} for every whole hour in [start_dt, end_dt) that is closed."""
    blocks = blocks_between(start_dt, end_dt, stadium_id)
    out = {}
    if not blocks:
        return out
    cursor = start_dt.replace(minute=0, second=0, microsecond=0)
    while cursor < end_dt:
        for b in blocks:
            if b.covers(stadium_id, cursor, 1):
                out[cursor] = b
                break
        cursor += timedelta(hours=1)
    return out


# ---------------------------------------------------------------------------
# Pricing (same rules as the public booking flow: happy-hour discount per hour)
# ---------------------------------------------------------------------------
def is_discount_hour(hour, start, end):
    hour, start, end = int(hour) % 24, int(start) % 24, int(end) % 24
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def court_price(stadium, settings):
    price = getattr(stadium, 'price_per_hour', None) or getattr(settings, 'price_per_hour', None)
    return int(price or FALLBACK_PRICE)


def quote(start_hour, hours, settings, price_per_hour):
    """(original, final, discount_amount, applied_percentage) for a slot."""
    hours = max(1, int(hours or 1))
    pct = int(getattr(settings, 'discount_percentage', 0) or 0)
    ds = getattr(settings, 'discount_start_hour', None)
    de = getattr(settings, 'discount_end_hour', None)
    ds = 12 if ds is None else int(ds)
    de = 16 if de is None else int(de)
    original = price_per_hour * hours
    final = 0.0
    discounted = 0
    for i in range(hours):
        h = (int(start_hour) + i) % 24
        if pct > 0 and is_discount_hour(h, ds, de):
            discounted += 1
            final += price_per_hour * (1 - pct / 100)
        else:
            final += price_per_hour
    final = int(round(final))
    return original, final, int(round(original - final)), (pct if discounted else 0)

