"""Paying on the website with the membership card: exact Card ID + PIN, with a lock after wrong tries.

Used by the online store and the court booking page. In-process counters, like utils/rate_limit.
"""
import time

_CARD_FAILS = {}
_CARD_LOCK_TRIES, _CARD_LOCK_SECONDS = 5, 15 * 60


def card_locked(*keys):
    now = time.monotonic()
    for k in keys:
        tries = [t for t in _CARD_FAILS.get(k, []) if now - t < _CARD_LOCK_SECONDS]
        _CARD_FAILS[k] = tries
        if len(tries) >= _CARD_LOCK_TRIES:
            return True
    return False


def card_failed(*keys):
    for k in keys:
        _CARD_FAILS.setdefault(k, []).append(time.monotonic())


def card_by_number(raw):
    """Exact card number only (never phone, link or NFC tag), so nobody can pay by guessing a phone number."""
    from app.models.membership import Member
    code = (raw or '').strip().upper().replace(' ', '')
    if len(code) < 6:
        return None
    if not code.startswith('ALP-M-'):
        code = 'ALP-M-' + code.replace('ALP-M', '').lstrip('-')
    return Member.query.filter_by(card_number=code).first()


def check_card(card_number, pin, ip):
    """Returns (member, error_key). error_key is a website text key, or None when the card may pay."""
    member = card_by_number(card_number)
    keys = (('ip', ip or '-'),) + ((('card', member.id),) if member else ())
    if card_locked(*keys):
        return None, 'ws_card_err_locked'
    if member and not member.has_pin:
        return None, 'ws_card_err_nopin'
    if not member or not member.check_pin((pin or '').strip()):
        card_failed(*keys)
        return None, 'ws_card_err_wrong'
    if not member.can_use:
        return None, 'ws_card_err_off'
    return member, None
