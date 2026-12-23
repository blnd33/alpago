"""Coach lessons: free times, booking, status changes and payment.

A time is free for a lesson when
- it is one of the coach's weekly teaching hours (every hour of the lesson),
- it is inside opening hours and not in the past,
- the coach has no other active lesson then, and
- at least one bookable court is free (no booking, closure or other lesson).

Booking a lesson holds the first free court with a CourtBlock (kind 'lesson').
"""
from datetime import date, datetime, timedelta
from urllib.parse import quote

from app import db
from app.models.coach import Coach
from app.models.coach_lesson import CoachLesson
from app.models.court_block import CourtBlock
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.services.slots import slot_start, slot_problem
from app.utils.hours import venue_hours
from app.utils.formatting import format_clock

MAX_HOURS = 2
BOOK_AHEAD_DAYS = 21


class LessonError(ValueError):
    """A guest- or staff-facing problem (time taken, coach not teaching...)."""


def settings():
    return Settings.query.first() or Settings()


def phone_digits(phone):
    return ''.join(ch for ch in (phone or '') if ch.isdigit())


def wa_number(phone):
    p = phone_digits(phone)
    if p.startswith('00'):
        p = p[2:]
    elif p.startswith('0'):
        p = '964' + p[1:]
    return p


def bookable_coaches():
    return [c for c in Coach.query.filter_by(is_active=True).order_by(Coach.id).all() if c.bookable]


def courts():
    return Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()


# ---------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------
def coach_busy(coach_id, start, end, exclude_id=None):
    q = CoachLesson.query.filter(CoachLesson.coach_id == coach_id, CoachLesson.status.in_(CoachLesson.ACTIVE),
                                 CoachLesson.start_at < end,
                                 CoachLesson.start_at > start - timedelta(hours=MAX_HOURS + 1))
    if exclude_id:
        q = q.filter(CoachLesson.id != exclude_id)
    return any(lsn.start_at < end and start < lsn.end_at for lsn in q.all())


def free_court(start, hours, prefer_id=None):
    options = courts()
    if prefer_id:
        options.sort(key=lambda c: c.id != int(prefer_id))
    for court in options:
        if slot_problem(court.id, start, hours) is None:
            return court
    return None


def lesson_starts(coach, day, hours=1, now=None):
    """[(hour, start_datetime, court)] the guest can pick for `hours` on venue day `day`."""
    s = settings()
    hours = max(1, min(MAX_HOURS, int(hours or 1)))
    now = now or datetime.now()
    open_hours = venue_hours(s)
    teaching = set(coach.hours_for(day.weekday()))
    out = []
    for i, h in enumerate(open_hours):
        block = open_hours[i:i + hours]
        if len(block) < hours or any(x not in teaching for x in block):
            continue
        start = slot_start(day, h, s)
        if start <= now:
            continue
        end = start + timedelta(hours=hours)
        if coach_busy(coach.id, start, end):
            continue
        court = free_court(start, hours)
        if court:
            out.append((h, start, court))
    return out


def upcoming_days(coach, count=BOOK_AHEAD_DAYS):
    """Venue days in the booking window on which the coach teaches."""
    today = date.today()
    return [today + timedelta(days=i) for i in range(count) if coach.hours_for((today + timedelta(days=i)).weekday())]


# ---------------------------------------------------------------------------
# Booking and status
# ---------------------------------------------------------------------------
def _hold_court(lesson, court):
    lesson.stadium_id = court.id
    lesson.court_block = CourtBlock(stadium_id=court.id, start_at=lesson.start_at, end_at=lesson.end_at, kind='lesson',
                                    reason=f'Session · {lesson.coach.name} · {lesson.player_name}'[:200],
                                    created_by=lesson.created_by)


def book(coach, day, hour, hours, name, phone, players=1, level=None, note=None, source='website',
         user_id=None, stadium_id=None, check_hours=True):
    """Create a lesson and hold its court. Staff bookings (source 'admin') are confirmed at once
    and may go outside the coach's weekly hours (check_hours=False)."""
    s = settings()
    name, phone = (name or '').strip()[:100], (phone or '').strip()[:20]
    if not coach or not coach.is_active:
        raise LessonError('Choose a coach.')
    if source == 'website' and not coach.bookable:
        raise LessonError('This coach is not taking sessions online right now.')
    if not name or len(phone_digits(phone)) < 7:
        raise LessonError('Enter your name and phone number.')
    if source == 'website':
        from app.services import noshow
        if noshow.blocked(phone):
            raise LessonError(NOSHOW_MSG)
    if not isinstance(day, date):
        raise LessonError('Choose a day.')
    hours = max(1, min(MAX_HOURS, int(hours or 1)))
    try:
        hour = int(hour) % 24
    except (TypeError, ValueError):
        raise LessonError('Choose a time.')
    open_hours = venue_hours(s)
    if hour not in open_hours:
        raise LessonError('Choose a time inside opening hours.')
    i = open_hours.index(hour)
    block = open_hours[i:i + hours]
    if len(block) < hours:
        raise LessonError('That session would run past closing time.')
    if check_hours and any(x not in coach.hours_for(day.weekday()) for x in block):
        raise LessonError(f'{coach.name} does not teach at that time.')
    if source == 'website' and day > date.today() + timedelta(days=BOOK_AHEAD_DAYS):
        raise LessonError(f'Sessions can be booked up to {BOOK_AHEAD_DAYS} days ahead.')
    start = slot_start(day, hour, s)
    if start <= datetime.now():
        raise LessonError('That time has already passed.')
    end = start + timedelta(hours=hours)
    if coach_busy(coach.id, start, end):
        raise LessonError(f'{coach.name} already has a session at that time.')
    court = None
    if stadium_id:
        court = db.session.get(Stadium, int(stadium_id))
        if not court or slot_problem(court.id, start, hours) is not None:
            raise LessonError('That court is not free at that time.')
    else:
        court = free_court(start, hours)
    if not court:
        raise LessonError('No court is free at that time. Please choose another time.')
    lesson = CoachLesson(coach_id=coach.id, day=day, start_at=start, hours=hours, player_name=name, player_phone=phone,
                         players=max(1, min(4, int(players or 1))), level=level if level in CoachLesson.LEVELS else None,
                         note=(note or '').strip()[:300] or None, price=int(coach.lesson_price or 0) * hours,
                         source=source, created_by=user_id,
                         status='confirmed' if source == 'admin' else 'pending',
                         confirmed_at=datetime.utcnow() if source == 'admin' else None)
    lesson.coach = coach
    db.session.add(lesson)
    _hold_court(lesson, court)
    db.session.commit()
    if source == 'website':
        try:
            from app.services.notify import notify_admins
            notify_admins(title='New session request',
                          message=f'{name} · {coach.name} · {day:%d %b} {format_clock(start)} · {court.name}',
                          url='/admin/lessons', ntype='lesson_request')
        except Exception as exc:
            print('Notify error:', exc)
    return lesson


def confirm(lesson):
    if lesson.status != 'pending':
        raise LessonError('Only a pending session can be confirmed.')
    lesson.status, lesson.confirmed_at = 'confirmed', datetime.utcnow()
    db.session.commit()


def cancel(lesson, reason=None):
    """Cancel and free the court (people on the waitlist for that time are told)."""
    if lesson.status not in CoachLesson.ACTIVE:
        raise LessonError('This session is not active.')
    lesson.status, lesson.cancelled_at = 'cancelled', datetime.utcnow()
    lesson.cancel_reason = (reason or '').strip()[:200] or None
    court_id, start, end = lesson.stadium_id, lesson.start_at, lesson.end_at
    if lesson.court_block is not None:
        db.session.delete(lesson.court_block)
        lesson.court_block = None
    db.session.commit()
    if court_id and end > datetime.now():
        try:
            from app.services.waitlist_service import check_waitlist_between
            check_waitlist_between(court_id, start, end)
        except Exception as exc:
            db.session.rollback()
            print('Waitlist check error:', exc)


def set_outcome(lesson, status):
    """After the lesson: completed or no-show (the court hold stays as history)."""
    if status not in ('completed', 'no_show'):
        raise LessonError('Unknown status.')
    if lesson.status not in ('pending', 'confirmed', 'completed', 'no_show'):
        raise LessonError('This session was cancelled.')
    lesson.status = status
    db.session.commit()


def mark_paid(lesson, amount, method='cash'):
    amount = int(amount or 0)
    if amount < 0:
        raise LessonError('Enter the amount received.')
    if lesson.status == 'cancelled':
        raise LessonError('This session was cancelled.')
    lesson.paid_amount = amount
    lesson.paid_method = (method if method in ('cash', 'card') else 'cash') if amount else None
    # Local time, like POS payments: Reports and Owner live group money by the local day.
    lesson.paid_at = datetime.now() if amount else None
    if amount and lesson.status == 'pending':
        lesson.status, lesson.confirmed_at = 'confirmed', datetime.utcnow()
    db.session.commit()


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
REMIND_WITHIN = timedelta(hours=36)
NOSHOW_MSG = ('We could not book this online because of missed bookings on this number. '
              'Please message us on WhatsApp and we will book it for you.')


def is_reminder_due(lesson, now=None):
    """A confirmed session starting within the next 36 hours: staff send a reminder rather than a confirmation."""
    now = now or datetime.now()
    return lesson.status == 'confirmed' and now < lesson.start_at <= now + REMIND_WITHIN


def player_whatsapp(lesson, status_url=None):
    phone = wa_number(lesson.player_phone)
    if not phone:
        return None
    site = (settings().site_name or 'Alpago')
    if is_reminder_due(lesson):
        when = 'today' if lesson.start_at.date() == datetime.now().date() else 'tomorrow' \
            if lesson.start_at.date() == datetime.now().date() + timedelta(days=1) else f'on {lesson.day:%a %d %b}'
        msg = (f'{site}: a reminder that your session with {lesson.coach.name} is {when} at {format_clock(lesson.start_at)}'
               + (f' on {lesson.court_name}' if lesson.court_name else '') + '. See you there!'
               + (f' Need to change it? {status_url}' if status_url else ''))
    elif lesson.status == 'cancelled':
        msg = (f'{site}: your session with {lesson.coach.name} on {lesson.day:%a %d %b} at {format_clock(lesson.start_at)} '
               f'was cancelled.' + (f' {lesson.cancel_reason}' if lesson.cancel_reason else '') + ' Sorry, we hope to see you soon.')
    else:
        msg = (f'{site}: your session with {lesson.coach.name} is confirmed for {lesson.day:%a %d %b}, '
               f'{lesson.time_label}' + (f' on {lesson.court_name}' if lesson.court_name else '') +
               (f'. Price {lesson.price:,} IQD, pay at the venue' if lesson.price else '') +
               f'. Booking code {lesson.code}.' + (f' Details: {status_url}' if status_url else ''))
    return f'https://wa.me/{phone}?text={quote(msg)}'


def coach_whatsapp(coach, link):
    phone = wa_number(coach.phone)
    if not phone:
        return None
    site = (settings().site_name or 'Alpago')
    msg = f'{site}: hi {coach.name}, this is your private session schedule. Keep the link to yourself: {link}'
    return f'https://wa.me/{phone}?text={quote(msg)}'
