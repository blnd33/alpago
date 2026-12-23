"""Small live touches on the public website, each switched on/off in Admin > Website > Extras.

happy_hour()   the quiet-hours discount running right now, with the seconds left (venue time)
weather()      Duhok weather from Open-Meteo (no key; only the venue's coordinates are sent),
               cached so the site calls out at most every 45 minutes and stays silent on failure
courts_now()   how many courts are free this hour, or when the next one frees up
flag(name)     the on/off switches

All times are venue time (Iraq, UTC+3), whatever the server or the visitor's clock says.
"""
import json
import threading
import time as _time
import urllib.request
from datetime import datetime, timedelta, timezone

from flask import current_app, has_app_context

from app.services import site_content

VENUE_TZ = timezone(timedelta(hours=3))
DUHOK = (36.8669, 42.9503)

# Option key -> (label in the admin, default)
FLAGS = {
    'x_live_on': ('Live court status on the home page (courts free now / next free time)', '1'),
    'x_happy_on': ('Happy-hour countdown on the home and booking pages', '1'),
    'x_weather_on': ('Weather message on the home page (Duhok weather from Open-Meteo)', '1'),
    'x_sound_on': ('A soft “pop” when hovering the buttons (starts after the visitor’s first click on the page)', '1'),
    'x_games_on': ('Matchmake (players find partners, four book a court)', '1'),
    'x_preorder_on': ('Lounge pre-order with a court booking', '1'),
    'x_rebook_on': ('“Same time next week?” on the booking confirmation', '1'),
    'x_week_on': ('Week calendar: every free hour of the week in one grid (/booking/week)', '1'),
    'x_gifts_on': ('Gift cards (bought on the website, paid at the club)', '1'),
    'x_guest_manage_on': ('Guests can cancel or move their own booking from the booking page', '1'),
    'x_guest_history_on': ('“My bookings”: guests see all their bookings, remembered on their phone after they book', '1'),
}
# Option key -> (label, default, min, max)
NUMBERS = {
    'x_wx_hot': ('“Too hot” message from (°C)', 35, 20, 55),
    'x_wx_cold': ('“Cold” message at or below (°C)', 5, -20, 20),
    'x_gift_months': ('Gift cards can be used for (months)', 12, 1, 36),
    'x_gift_remind_first': ('Gift cards: first reminder, days before they expire (0 = off)', 30, 0, 90),
    'x_gift_remind_last': ('Gift cards: last reminder, days before they expire (0 = off)', 7, 0, 60),
    'x_card_remind_first': ('Membership cards: first reminder, days before they expire (0 = off)', 30, 0, 90),
    'x_card_remind_last': ('Membership cards: last reminder, days before they expire (0 = off)', 7, 0, 60),
    'x_guest_cancel_hours': ('Guests cancel online until this many hours before (later they send a request)', 24, 0, 168),
    'x_guest_move_hours': ('Guests move a booking online until this many hours before', 24, 0, 168),
    'x_guest_moves': ('How many times a guest may move one booking online (0 = moving off)', 2, 0, 5),
    'x_noshow_limit': ('Repeat no-shows: a phone with this many no-shows in 6 months can no longer book online (0 = off)', 2, 0, 10),
    'x_backup_email_days': ('Email a database backup to the monthly report addresses every … days (0 = off)', 7, 0, 30),
}


def now():
    return datetime.now(VENUE_TZ)


def flag(name):
    return site_content.opt(name, FLAGS[name][1]) == '1'


def number(name):
    _label, default, lo, hi = NUMBERS[name]
    try:
        return max(lo, min(hi, int(site_content.opt(name, default))))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Happy hour
# ---------------------------------------------------------------------------
def happy_hour(settings, at=None):
    """{'pct', 'seconds_left', 'end_hour'} while the quiet-hours discount runs, else None."""
    if not settings or not flag('x_happy_on'):
        return None
    pct = int(settings.discount_percentage or 0)
    if pct <= 0 or settings.discount_start_hour is None or settings.discount_end_hour is None:
        return None
    from app.routes.booking import is_discount_hour
    start, end = int(settings.discount_start_hour) % 24, int(settings.discount_end_hour) % 24
    at = at or now()
    if not is_discount_hour(at.hour, start, end):
        return None
    end_at = at.replace(hour=end, minute=0, second=0, microsecond=0)
    if end_at <= at:
        end_at += timedelta(days=1)
    return {'pct': pct, 'seconds_left': int((end_at - at).total_seconds()), 'end_hour': end}


# ---------------------------------------------------------------------------
# Weather
# ---------------------------------------------------------------------------
_WX = {'at': 0.0, 'data': None}
_WX_LOCK = threading.Lock()
WX_TTL, WX_FAIL_TTL = 45 * 60, 10 * 60
RAIN_CODES = set(range(51, 68)) | {80, 81, 82, 95, 96, 99}
SNOW_CODES = set(range(71, 78)) | {85, 86}
CLEAR_CODES = {0, 1, 2}
FOG_CODES = {45, 48}


def _fetch_weather():
    url = ('https://api.open-meteo.com/v1/forecast?latitude=%.4f&longitude=%.4f'
           '&current=temperature_2m,weather_code&timezone=Asia%%2FBaghdad' % DUHOK)
    req = urllib.request.Request(url, headers={'User-Agent': 'venue-website/1.0'})
    with urllib.request.urlopen(req, timeout=2.5) as resp:
        cur = json.loads(resp.read().decode('utf-8')).get('current') or {}
    return {'temp': round(float(cur['temperature_2m'])), 'code': int(cur.get('weather_code') or 0)}


def _current_weather():
    if has_app_context() and current_app.config.get('TESTING'):
        return _WX.get('test')          # tests set this by hand; never call out
    with _WX_LOCK:
        age = _time.time() - _WX['at']
        if _WX['data'] is not None and age < WX_TTL:
            return _WX['data']
        if _WX['data'] is None and _WX['at'] and age < WX_FAIL_TTL:
            return None
        try:
            _WX['data'] = _fetch_weather()
        except Exception:
            _WX['data'] = None
        _WX['at'] = _time.time()
        return _WX['data']


def weather():
    """(text key, temperature) for the home page, or None."""
    if not flag('x_weather_on'):
        return None
    wx = _current_weather()
    if not wx:
        return None
    temp, code = wx['temp'], wx['code']
    if code in RAIN_CODES or code in SNOW_CODES:
        return ('ws_wx_rain', temp)
    if temp >= number('x_wx_hot'):
        return ('ws_wx_hot', temp)
    if temp <= number('x_wx_cold'):
        return ('ws_wx_cold', temp)
    if code in CLEAR_CODES:
        return ('ws_wx_nice', temp)
    if code in FOG_CODES:
        return ('ws_wx_fog', temp)
    return ('ws_wx_cloudy', temp)          # overcast or anything else: the line always shows


# ---------------------------------------------------------------------------
# Live court status
# ---------------------------------------------------------------------------
def courts_now(settings, at=None):
    """What the courts are doing this hour (venue time), for the home page.

    {'state': 'free', 'free': n, 'total': n}     n courts have nothing booked or closed this hour
    {'state': 'full', 'next': hour or None}      all taken; next free start hour today (None: none)
    {'state': 'closed', 'opens': hour}           the venue is closed this hour
    None                                          switched off, or no courts on the website
    Pending bookings count as taken, exactly like the booking page.
    """
    if not flag('x_live_on'):
        return None
    from app.models.stadium import Stadium
    from app.services.slots import slot_problem
    from app.utils.hours import venue_hours
    courts = (Stadium.query.filter_by(is_active=True, show_in_booking=True)
              .order_by(Stadium.sort_order, Stadium.id).all())
    if not courts:
        return None
    here = (at or now()).replace(tzinfo=None, minute=0, second=0, microsecond=0)
    open_hours = set(venue_hours(settings))
    if here.hour not in open_hours:
        for k in range(1, 25):
            if (here.hour + k) % 24 in open_hours:
                return {'state': 'closed', 'opens': (here.hour + k) % 24}
        return None

    def free_at(dt):
        return [c for c in courts if not slot_problem(c.id, dt, 1)]

    free = free_at(here)
    if free:
        return {'state': 'free', 'free': len(free), 'total': len(courts)}
    for k in range(1, 25):
        dt = here + timedelta(hours=k)
        if dt.hour not in open_hours:
            break
        if free_at(dt):
            return {'state': 'full', 'next': dt.hour}
    return {'state': 'full', 'next': None}
