"""Venue opening-hours helpers, including the past-midnight rule.

If closing_hour < opening_hour the venue closes after midnight (e.g. 08:00 -> 01:00).
Slots between 00:00 and closing_hour are *stored* on the next calendar date but
*belong* (are displayed) on the previous "venue day". See Booking.display_date.
"""
from datetime import timedelta

from app import db


def _int(value, default):
    return default if value is None else int(value)


def venue_hours(settings):
    """Ordered list of bookable start hours for one venue day."""
    opening = _int(getattr(settings, 'opening_hour', None), 8) % 24
    closing = _int(getattr(settings, 'closing_hour', None), 1) % 24
    if opening == closing:
        return list(range(24))
    if opening < closing:
        return list(range(opening, closing))
    return list(range(opening, 24)) + list(range(0, closing))


def is_after_midnight_hour(hour, settings):
    opening = _int(getattr(settings, 'opening_hour', None), 8)
    closing = _int(getattr(settings, 'closing_hour', None), 1)
    return opening > closing and int(hour) < closing


def venue_day_filter(model, day, settings):
    """SQLAlchemy condition selecting rows that belong to venue day `day`."""
    opening = _int(getattr(settings, 'opening_hour', None), 8)
    closing = _int(getattr(settings, 'closing_hour', None), 1)
    hour = db.extract('hour', model.start_time)
    if opening > closing:
        return db.or_(
            db.and_(model.date == day, hour >= closing),
            db.and_(model.date == day + timedelta(days=1), hour < closing),
        )
    return model.date == day


def hour_label(hour):
    from app.utils.formatting import format_hour
    return format_hour(hour)
