"""No-shows: guests who booked and never came.

Staff mark a past court booking or coach session "No-show". Each phone's no-shows in the last
WINDOW_DAYS are counted across both; staff see the count next to the guest, and once it reaches the
limit set in Website settings (x_noshow_limit, 0 = off) that phone can no longer book online. The
guest is asked to message the club instead, and staff can still book them at the counter. Undoing a
no-show (marking it played) lifts the block.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import func

WINDOW_DAYS = 180


def phone_key(raw):
    digits = ''.join(ch for ch in (raw or '') if ch.isdigit())
    return digits[-10:] if len(digits) >= 7 else None


def _bare(col):
    for ch in (' ', '-', '+', '(', ')', '.'):
        col = func.replace(col, ch, '')
    return col


def count(phone, today=None):
    """No-shows (court bookings + coach sessions) for this phone in the last WINDOW_DAYS."""
    key = phone_key(phone)
    if not key:
        return 0
    from app.models.booking import Booking
    from app.models.coach_lesson import CoachLesson
    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    rows = Booking.query.with_entities(Booking.customer_phone).filter(
        Booking.status == 'no_show', Booking.date >= since, _bare(Booking.customer_phone).like(f'%{key[-7:]}')).all()
    n = sum(1 for (p,) in rows if phone_key(p) == key)
    rows = CoachLesson.query.with_entities(CoachLesson.player_phone).filter(
        CoachLesson.status == 'no_show', CoachLesson.day >= since, _bare(CoachLesson.player_phone).like(f'%{key[-7:]}')).all()
    return n + sum(1 for (p,) in rows if phone_key(p) == key)


def counts(phones):
    """{phone: no-shows} for a page of rows (only phones with at least one)."""
    out = {}
    for p in {p for p in phones if p}:
        n = count(p)
        if n:
            out[p] = n
    return out


def limit():
    from app.services import site_extras
    return site_extras.number('x_noshow_limit')


def blocked(phone):
    """True when this phone may no longer book online."""
    n = limit()
    return bool(n) and count(phone) >= n


def is_past(booking, now=None):
    if not booking.date or not booking.start_time:
        return False
    return datetime.combine(booking.date, booking.start_time) <= (now or datetime.now())
