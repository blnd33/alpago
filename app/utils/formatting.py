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


def format_hour(value):
    try:
        return f'{int(value) % 24:02d}:00'
    except (TypeError, ValueError):
        return ''
