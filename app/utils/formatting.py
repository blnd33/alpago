"""Display helpers shared by templates (registered as Jinja filters)."""
from flask import session, has_request_context

_ARABIC_DIGITS = str.maketrans('0123456789', '٠١٢٣٤٥٦٧٨٩')

_CURRENCY = {'en': 'IQD', 'ar': 'د.ع', 'ku': 'د.ع'}


def _lang():
    if has_request_context():
        return session.get('lang', 'en')
    return 'en'


def format_iqd(value, lang=None, unit=True, native_digits=False):
    """40000 -> '40,000 IQD' (en) / '40,000 د.ع' (ar, ku).

    Admin/POS keep Western digits for scanning speed; the public site can
    pass native_digits=True for Arabic-Indic numerals.
    """
    lang = lang or _lang()
    try:
        amount = int(round(float(value or 0)))
    except (TypeError, ValueError):
        amount = 0
    text = f'{amount:,}'
    if native_digits and lang in ('ar', 'ku'):
        text = text.replace(',', '٬').translate(_ARABIC_DIGITS)
    if not unit:
        return text
    cur = _CURRENCY.get(lang, 'IQD')
    return f'{text} {cur}'


# Left-to-right mark: "8:00 PM" is digits then Latin letters, which an Arabic/Kurdish (RTL) page
# would draw as "PM 8:00". The invisible mark in front keeps it in reading order everywhere.
_LRM = '\u200e'


def _twelve(hour, minute=0, short=False):
    hour %= 24
    ap = 'AM' if hour < 12 else 'PM'
    return f'{hour % 12 or 12} {ap}' if short else f'{hour % 12 or 12}:{minute:02d} {ap}'


def format_clock(value, date_fmt=None, plain=False):
    """The one way a time is shown: 12-hour clock, '8:05 PM'.

    Takes a datetime/time, or a bare hour (int or numeric string) -> '8:00 PM'.
    With date_fmt (a strftime date pattern) the date goes first: '12 Dec 2026 8:05 PM'.
    Display text starts with a left-to-right mark (see _LRM); pass plain=True for files
    (CSV, PDF, spreadsheets) where an invisible character would get in the way.
    Returns '' for None or anything unreadable, so templates need no guards.
    """
    if value is None or value == '':
        return ''
    if hasattr(value, 'hour'):
        text = _twelve(value.hour, value.minute)
        if date_fmt:
            text = f'{value.strftime(date_fmt)} {text}'
    else:
        try:
            text = _twelve(int(value))
        except (TypeError, ValueError):
            return ''
    return text if plain else _LRM + text


def format_hour(value, short=False, plain=False):
    """Bare hour -> '8:00 PM', or '8 PM' with short=True for tight spots (Jinja filter `hour`)."""
    if value is None or value == '' or hasattr(value, 'hour'):
        return ''
    try:
        text = _twelve(int(value), short=short)
    except (TypeError, ValueError):
        return ''
    return text if plain else _LRM + text
