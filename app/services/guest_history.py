"""My bookings: a guest's own booking history, without an account or a password.

The browser remembers the guest's phone number in a signed cookie once they have shown they own a booking:
they booked on this device, opened one of their booking links, or typed a booking code with the last 4
digits of its phone. From then on /booking/mine lists every booking made with that phone (website or at
the counter), upcoming first, with a link to open, cancel or move each one. "Not you?" forgets the device.
"""
from collections import Counter
from datetime import datetime, timedelta

from flask import current_app, request
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.models.booking import Booking
from app.services import site_extras

COOKIE = 'alp_guest'
MAX_AGE = 365 * 24 * 3600          # a year; refreshed whenever they book or open a booking
PAST_SHOWN = 30
PLAYED = ('completed', 'confirmed')


def on():
    return site_extras.flag('x_guest_history_on')


def phone_key(raw):
    """The last 10 digits, so 0750 123 4567, +964 750 123 4567 and 750-123-4567 are the same phone."""
    digits = ''.join(ch for ch in (raw or '') if ch.isdigit())
    return digits[-10:] if len(digits) >= 7 else None


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='guest-history')


def remember(resp, phone, name=None):
    """Remember this guest on this browser (called on a response)."""
    key = phone_key(phone)
    if not key or not on():
        return resp
    token = _signer().dumps({'p': key, 'n': (name or '')[:60]})
    resp.set_cookie(COOKIE, token, max_age=MAX_AGE, httponly=True, samesite='Lax',
                    secure=request.is_secure or current_app.config.get('SESSION_COOKIE_SECURE', False))
    return resp


def forget(resp):
    resp.delete_cookie(COOKIE, samesite='Lax')
    return resp


def current():
    """{'phone': key, 'name': ...} for the remembered guest, or None."""
    raw = request.cookies.get(COOKIE)
    if not raw or not on():
        return None
    try:
        data = _signer().loads(raw, max_age=MAX_AGE)
    except BadSignature:
        return None
    key = phone_key(data.get('p'))
    return {'phone': key, 'name': data.get('n') or ''} if key else None


def bookings_for(key):
    """Every booking made with this phone, newest first."""
    if not key:
        return []
    from sqlalchemy import func
    bare = Booking.customer_phone
    for ch in (' ', '-', '+', '(', ')', '.'):
        bare = func.replace(bare, ch, '')          # phones are saved as typed: "0750 111 2233", "+964-750…"
    rows = (Booking.query.filter(bare.like(f'%{key[-7:]}'))
            .order_by(Booking.date.desc(), Booking.start_time.desc()).limit(400).all())
    return [b for b in rows if phone_key(b.customer_phone) == key]


def lessons_for(key):
    """Every coach session booked with this phone, newest first."""
    if not key:
        return []
    from sqlalchemy import func
    from app.models.coach_lesson import CoachLesson
    bare = CoachLesson.player_phone
    for ch in (' ', '-', '+', '(', ')', '.'):
        bare = func.replace(bare, ch, '')
    rows = (CoachLesson.query.filter(bare.like(f'%{key[-7:]}'))
            .order_by(CoachLesson.start_at.desc()).limit(200).all())
    return [x for x in rows if phone_key(x.player_phone) == key]


def _starts(b):
    return datetime.combine(b.date, b.start_time) if b.date and b.start_time else None


def history(key, now=None):
    """What the My bookings page shows."""
    now = now or site_extras.now().replace(tzinfo=None)
    rows = bookings_for(key)
    upcoming, past = [], []
    for b in rows:
        start = _starts(b)
        if start and start + timedelta(hours=float(b.duration_hours or 1)) > now and b.status in ('pending', 'confirmed', 'pending_cancel'):
            upcoming.append(b)
        else:
            past.append(b)
    upcoming.sort(key=lambda b: _starts(b) or now)
    sessions = lessons_for(key)
    s_next = sorted((x for x in sessions if x.is_active and x.end_at > now), key=lambda x: x.start_at)
    s_past = [x for x in sessions if x not in s_next][:PAST_SHOWN]
    played = [b for b in past if b.status in PLAYED]
    courts = Counter(b.stadium.name for b in played if b.stadium)
    hours = sum(float(b.duration_hours or 1) for b in played)
    latest = rows[0] if rows else None
    newest_session = sessions[0] if sessions else None
    return {
        'sessions_upcoming': s_next,
        'sessions_past': s_past,
        'upcoming': upcoming,
        'past': past[:PAST_SHOWN],
        'more_past': max(0, len(past) - PAST_SHOWN),
        'games': len(played),
        'hours': int(hours) if hours == int(hours) else round(hours, 1),
        'favourite': courts.most_common(1)[0][0] if courts else None,
        'since': min((b.date for b in rows if b.date), default=None),
        'name': (latest.customer_name if latest else (newest_session.player_name if newest_session else '')) or '',
        'phone': (latest.customer_phone if latest else (newest_session.player_phone if newest_session else '')) or '',
    }


def prefill():
    """Name and phone for the booking form, from the remembered guest's latest booking."""
    me = current()
    if not me:
        return {}
    rows = bookings_for(me['phone'])
    if rows:
        return {'name': rows[0].customer_name or me['name'], 'phone': rows[0].customer_phone or ''}
    sessions = lessons_for(me['phone'])
    if sessions:
        return {'name': sessions[0].player_name or me['name'], 'phone': sessions[0].player_phone or ''}
    return {'name': me['name'], 'phone': ''}
