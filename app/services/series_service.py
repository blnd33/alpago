"""Recurring (weekly) bookings.

A series is "every <weekday> at <hour> on <court> for N weeks". Creating it books
every week that is free; weeks where the court is already booked or closed are
skipped and shown on the series page so staff can sort them out by hand.
"""
from datetime import datetime, timedelta

from app import db
from app.models.booking import Booking
from app.models.booking_series import BookingSeries
from app.models.settings import Settings
from app.services.slots import slot_start, slot_problem, quote, court_price

MAX_WEEKS = 52


def plan(stadium_id, first_day, start_hour, duration, weeks, settings=None, skip_days=()):
    """One row per week: {'day', 'start', 'ok', 'reason', 'booking'}."""
    settings = settings or Settings.query.first()
    rows = []
    now = datetime.now()
    for i in range(max(1, min(MAX_WEEKS, int(weeks)))):
        day = first_day + timedelta(weeks=i)
        if day in skip_days:
            continue
        start = slot_start(day, start_hour, settings)
        row = {'day': day, 'start': start, 'ok': True, 'reason': None, 'booking': None, 'block': None}
        if start < now:
            row.update(ok=False, reason='past')
        else:
            problem = slot_problem(stadium_id, start, duration)
            if problem:
                kind, obj = problem
                row.update(ok=False, reason=kind, **({'block': obj} if kind == 'closed' else {'booking': obj}))
        rows.append(row)
    return rows


def _make_booking(series, start, settings, status, user_id):
    duration = int(series.duration_hours)
    end = start + timedelta(hours=duration)
    if series.price_per_session:  # an agreed price per session is the final price
        original = final = int(series.price_per_session)
        discount, pct = 0, 0
    else:  # court price with the usual happy-hour discount
        original, final, discount, pct = quote(series.start_hour, duration, settings,
                                               court_price(series.stadium, settings))
    booking = Booking(
        stadium_id=series.stadium_id, customer_name=series.customer_name, customer_phone=series.customer_phone,
        date=start.date(), start_time=start.time(), end_time=end.time(), duration_hours=duration,
        original_price=original, discount_percentage=pct, discount_amount=discount, final_price=final,
        status=status, source='admin', series_id=series.id,
        notes=f'Recurring: {series.summary}' + (f'\n{series.notes}' if series.notes else ''),
    )
    if status == 'confirmed':
        booking.confirmed_at = datetime.utcnow()
        booking.confirmed_by = user_id
    db.session.add(booking)
    return booking


def create(stadium, customer_name, customer_phone, first_day, start_hour, duration, weeks,
           price_per_session=None, status='confirmed', notes=None, user_id=None):
    """Create the series and book every free week. Returns (series, created_rows, skipped_rows)."""
    settings = Settings.query.first()
    series = BookingSeries(
        stadium_id=stadium.id, customer_name=customer_name, customer_phone=customer_phone,
        weekday=first_day.weekday(), start_hour=int(start_hour) % 24, duration_hours=int(duration),
        first_day=first_day, weeks=int(weeks), price_per_session=float(price_per_session or 0),
        notes=notes, created_by=user_id,
    )
    db.session.add(series)
    db.session.flush()
    rows = plan(stadium.id, first_day, start_hour, duration, weeks, settings)
    created, skipped = [], []
    for row in rows:
        if row['ok']:
            row['booking'] = _make_booking(series, row['start'], settings, status, user_id)
            created.append(row)
        else:
            skipped.append(row)
    db.session.commit()
    return series, created, skipped


def extend(series, extra_weeks, status='confirmed', user_id=None):
    settings = Settings.query.first()
    first_new = series.first_day + timedelta(weeks=series.weeks)
    rows = plan(series.stadium_id, first_new, series.start_hour, series.duration_hours, extra_weeks, settings)
    created = 0
    for row in rows:
        if row['ok']:
            _make_booking(series, row['start'], settings, status, user_id)
            created += 1
    series.weeks = min(MAX_WEEKS * 2, series.weeks + int(extra_weeks))
    series.status = 'active'
    db.session.commit()
    return created, len(rows) - created


def cancel_from(series, from_day, reason='Recurring booking cancelled'):
    """Cancel every active booking of the series on/after from_day (venue days). Returns how many."""
    from app.services.waitlist_service import on_booking_freed
    cancelled = []
    for b in series.bookings:
        if b.status in ('pending', 'confirmed', 'pending_cancel') and b.display_date >= from_day:
            b.status = 'cancelled'
            b.confirmed_at = None
            b.rejection_reason = reason
            cancelled.append(b)
    if not series.upcoming_bookings() or from_day <= series.first_day:
        series.status = 'cancelled'
    db.session.commit()
    for b in cancelled:
        on_booking_freed(b)
    return len(cancelled)


def weeks_overview(series):
    """Every planned week with its booking (or None when it was skipped)."""
    settings = Settings.query.first()
    by_day = {}
    for b in series.bookings:
        by_day.setdefault(b.display_date, []).append(b)
    out = []
    for i in range(series.weeks):
        day = series.first_day + timedelta(weeks=i)
        bookings = by_day.get(day, [])
        booking = next((b for b in bookings if b.status != 'cancelled'), bookings[0] if bookings else None)
        out.append({'day': day, 'start': slot_start(day, series.start_hour, settings), 'booking': booking})
    return out
