"""Gift cards: asked for on the website, paid at the club, used at the counter, on a POS bill
or put on a card.

Money is counted once: when staff mark the gift paid (Admin > Gift cards). Using it later only
moves value, like card credit being spent. On a POS bill the gift is a payment method ('gift'),
so the till does not count cash that never came in.
"""
from datetime import date

from app import db
from app.models.gift_card import GiftCard, GiftUse, STYLES, clean_code
from app.services import site_content, site_extras

MIN_AMOUNT, MAX_AMOUNT = 10_000, 2_000_000
DEFAULT_AMOUNTS = '40000, 80000, 100000, 200000'
MAX_UNPAID_PER_PHONE = 3


class GiftError(Exception):
    """Carries a website text key (public side) or a plain message (admin side)."""


def _digits(phone):
    return ''.join(ch for ch in (phone or '') if ch.isdigit())


def amounts():
    """The ready-made amounts offered on the gift page (Admin > Website > Extras)."""
    out = []
    for part in (site_content.opt('x_gift_amounts', DEFAULT_AMOUNTS) or DEFAULT_AMOUNTS).replace('،', ',').split(','):
        try:
            v = int(float(part.strip().replace(' ', '')))
        except ValueError:
            continue
        if MIN_AMOUNT <= v <= MAX_AMOUNT and v not in out:
            out.append(v)
    return out[:6] or [int(x) for x in DEFAULT_AMOUNTS.split(',')]


def valid_months():
    return site_extras.number('x_gift_months')


def add_months(day, months):
    m = day.month - 1 + months
    y, m = day.year + m // 12, m % 12 + 1
    return date(y, m, min(day.day, 28 if m == 2 else 30 if m in (4, 6, 9, 11) else 31))


def ask(amount, style, to_name, from_name, message, phone):
    """A visitor asks for a gift. It waits, unpaid, until staff take the money."""
    try:
        amount = int(float(str(amount).replace(',', '').strip()))
    except (TypeError, ValueError):
        raise GiftError('ws_gift_err_amount')
    if amount < MIN_AMOUNT or amount > MAX_AMOUNT or amount % 1000:
        raise GiftError('ws_gift_err_amount')
    to_name, from_name = (to_name or '').strip()[:80], (from_name or '').strip()[:80]
    digits = _digits(phone)
    if not to_name or not from_name or len(digits) < 7:
        raise GiftError('ws_gift_err_fields')
    waiting = [g for g in GiftCard.query.filter_by(status='unpaid').all() if _digits(g.buyer_phone) == digits]
    if len(waiting) >= MAX_UNPAID_PER_PHONE:
        raise GiftError('ws_gift_err_many')
    gift = GiftCard(amount=amount, balance=0, style=style if style in STYLES else STYLES[0], to_name=to_name,
                    from_name=from_name, message=(message or '').strip()[:300] or None, buyer_phone=(phone or '').strip()[:30])
    db.session.add(gift)
    db.session.commit()
    try:
        from app.routes.booking import safe_notify_admins
        safe_notify_admins(title='Gift card to collect payment for',
                           message=f'{gift.number}: {amount:,} IQD from {from_name} for {to_name}. Phone {gift.buyer_phone}.',
                           url='/admin/gifts', ntype='gift_requested')
    except Exception as exc:
        print('Gift notify error:', exc)
    return gift


def sell_at_counter(amount, style, to_name, from_name, message, phone, method, user_id=None, today=None):
    """Staff sell a gift at the club: it is created already paid, so its code works at once.

    Same amounts and names as the website; the buyer's phone is optional here.
    """
    try:
        amount = int(float(str(amount).replace(',', '').strip()))
    except (TypeError, ValueError):
        raise GiftError(f'Enter an amount between {MIN_AMOUNT:,} and {MAX_AMOUNT:,} IQD.')
    if amount < MIN_AMOUNT or amount > MAX_AMOUNT or amount % 1000:
        raise GiftError(f'Enter an amount between {MIN_AMOUNT:,} and {MAX_AMOUNT:,} IQD, in thousands.')
    to_name, from_name = (to_name or '').strip()[:80], (from_name or '').strip()[:80]
    if not to_name or not from_name:
        raise GiftError('Enter who the gift is for and who it is from.')
    phone = (phone or '').strip()[:30]
    if phone and len(_digits(phone)) < 7:
        raise GiftError('Check the phone number, or leave it empty.')
    if method not in ('cash', 'card'):
        raise GiftError('Choose cash or card.')
    gift = GiftCard(amount=amount, balance=0, style=style if style in STYLES else STYLES[0], to_name=to_name,
                    from_name=from_name, message=(message or '').strip()[:300] or None, buyer_phone=phone)
    db.session.add(gift)
    db.session.flush()
    return mark_paid(gift, method, user_id=user_id, today=today)


def extend(gift, until, reason, user_id=None, today=None):
    """Move a gift's use-by date later (a goodwill extension, or bringing an expired gift back).

    Only a paid gift with value left. The new date must be after today and after the old date, and
    at most three years away. Written in the gift's history (kind 'extend', amount 0).
    """
    from datetime import datetime as _dt, timedelta
    today = today or site_extras.now().date()
    if isinstance(until, str):
        try:
            until = _dt.strptime(until.strip(), '%Y-%m-%d').date()
        except ValueError:
            until = None
    if not until:
        raise GiftError('Choose the new use-by date.')
    if gift.status != 'active' or int(gift.balance or 0) <= 0:
        raise GiftError('Only a paid gift with value left can be extended.')
    if until <= today or (gift.expires_on and until <= gift.expires_on):
        raise GiftError('The new date must be later than today and later than the current use-by date.')
    if until > today + timedelta(days=3 * 366):
        raise GiftError('Choose a date within three years.')
    reason = (reason or '').strip()
    if len(reason) < 3:
        raise GiftError('Write why the gift is extended.')
    old = gift.expires_on
    gift.expires_on = until
    gift.reminder_stage = 0          # the reminders start again for the new date
    db.session.add(GiftUse(gift_id=gift.id, amount=0, kind='extend', user_id=user_id,
                           note=(f'Use-by moved from {old:%d/%m/%Y} to {until:%d/%m/%Y}: ' if old else
                                 f'Use-by set to {until:%d/%m/%Y}: ') + reason))
    db.session.commit()
    return old


def find(code_text):
    code = clean_code(code_text)
    return GiftCard.query.filter_by(code=code).first() if code else None


def mark_paid(gift, method, user_id=None, today=None):
    if gift.status != 'unpaid':
        raise GiftError('This gift is not waiting for payment.')
    from datetime import datetime
    today = today or site_extras.now().date()
    gift.status, gift.balance = 'active', gift.amount
    gift.paid_method = method if method in ('cash', 'card') else 'cash'
    gift.paid_at, gift.paid_by_id = datetime.now(), user_id
    gift.expires_on = add_months(today, valid_months())
    db.session.commit()
    return gift


def use(gift, amount, note=None, user_id=None, kind='counter', member_id=None, commit=True, pos_session_id=None,
        booking_id=None, order_id=None):
    """Take value from the gift. One conditional UPDATE, so two uses at once cannot both win."""
    try:
        amount = int(float(str(amount).replace(',', '').strip()))
    except (TypeError, ValueError):
        raise GiftError('Enter an amount.')
    if amount <= 0:
        raise GiftError('Enter an amount.')
    if not gift.usable(site_extras.now().date()):
        raise GiftError('This gift cannot be used (not paid, used up, expired or cancelled).')
    done = db.session.execute(
        db.update(GiftCard).where(GiftCard.id == gift.id, GiftCard.status == 'active', GiftCard.balance >= amount)
        .values(balance=GiftCard.balance - amount)).rowcount
    if not done:
        db.session.rollback()
        raise GiftError(f'Only {int(gift.balance):,} IQD left on this gift.')
    db.session.refresh(gift)
    if gift.balance < 0.5:
        gift.balance, gift.status = 0, 'used'
    row = GiftUse(gift_id=gift.id, amount=amount, kind=kind, note=(note or '').strip()[:200] or None,
                  user_id=user_id, member_id=member_id, pos_session_id=pos_session_id,
                  booking_id=booking_id, order_id=order_id)
    db.session.add(row)
    if commit:
        db.session.commit()
    return row


def to_card(gift, member, user_id=None):
    """Put everything left on the gift onto a membership card (credit only; no new money)."""
    from app.services import membership_service as ms
    left = int(gift.balance or 0)
    if left <= 0:
        raise GiftError('Nothing left on this gift.')
    use(gift, left, note=f'Put on card {member.card_number}', user_id=user_id, kind='card', member_id=member.id, commit=False)
    # its own kind: paid gift money, not promotional credit (money_in 0: it was counted when the gift was paid)
    ms.post(member, 'gift', credit_change=left, money_in=0, note=f'Gift card {gift.number}',
            user_id=user_id, commit=False)
    db.session.commit()
    return left


def undo(row, user_id=None):
    """Give back a counter use made by mistake."""
    if row.kind != 'counter' or row.amount <= 0:
        raise GiftError('Only a counter use can be given back.')
    if GiftUse.query.filter_by(gift_id=row.gift_id, kind='undo', note=f'Undo #{row.id}').first():
        raise GiftError('Already given back.')
    gift = row.gift
    gift.balance = float(gift.balance or 0) + row.amount
    if gift.status == 'used':
        gift.status = 'active'
    db.session.add(GiftUse(gift_id=gift.id, amount=-row.amount, kind='undo', note=f'Undo #{row.id}', user_id=user_id))
    db.session.commit()


def cancel(gift, reason=None, user_id=None, today=None, method=None):
    """Close a gift. Returns the IQD to give back to the buyer.

    Unpaid: just drop it (0). Paid: the buyer gets back what is left on it, even when part was
    used; that is written as a 'refund' use, so the reports count what was really given back.
    A paid gift needs a reason. An expired or used-up gift has nothing to give back.
    method: cash | card, how the buyer gets the money; by default the way the gift was paid.
    """
    from datetime import datetime
    if gift.status == 'unpaid':
        gift.status, gift.cancelled_at = 'cancelled', datetime.now()
        db.session.commit()
        return 0
    if gift.status == 'cancelled':
        raise GiftError('This gift is already cancelled.')
    if gift.status != 'active' or int(gift.balance or 0) <= 0:
        raise GiftError('Nothing is left on this gift to give back.')
    if gift.is_expired(today or site_extras.now().date()):
        raise GiftError('This gift has expired, so nothing is given back.')
    reason = (reason or '').strip()
    if len(reason) < 3:
        raise GiftError('Write why the money is given back.')
    method = method or gift.paid_method or 'cash'
    if method not in ('cash', 'card'):
        raise GiftError('Choose cash or card for the money given back.')
    refund = int(gift.balance)
    db.session.add(GiftUse(gift_id=gift.id, amount=refund, kind='refund', method=method,
                           note=f'Refunded: {reason}'[:200], user_id=user_id))
    gift.status, gift.balance, gift.cancelled_at = 'cancelled', 0, datetime.now()
    db.session.commit()
    return refund


# ---------------------------------------------------------------------------
# Paying a POS bill with a gift card
# ---------------------------------------------------------------------------
def for_pos(code_text, today=None):
    """The gift behind a code typed at the till, or GiftError saying why it cannot pay."""
    gift = find(code_text)
    if gift is None:
        raise GiftError('No gift card with that code. Check the code and try again.')
    today = today or site_extras.now().date()
    if gift.status == 'unpaid':
        raise GiftError(f'{gift.code} has not been paid for yet. Take the money and mark it paid in Admin > Gift cards first.')
    if gift.status == 'cancelled':
        raise GiftError(f'{gift.code} was cancelled.')
    if gift.is_expired(today):
        raise GiftError(f'{gift.code} expired on {gift.expires_on:%d %b %Y}.')
    if gift.status == 'used' or (gift.balance or 0) < 1:
        raise GiftError(f'Nothing is left on {gift.code}.')
    return gift


def pos_info(gift):
    """What the cashier sees after typing a code."""
    return {'id': gift.id, 'code': gift.code, 'number': gift.number, 'to_name': gift.to_name,
            'balance': int(gift.balance or 0),
            'expires_on': gift.expires_on.strftime('%d %b %Y') if gift.expires_on else None}


def pos_take(gift, amount, session_obj, user_id=None):
    """Pay part (or all) of a POS bill from the gift. Committed with the bill."""
    return use(gift, amount, note=f'POS bill #{session_obj.id} · {session_obj.get_location_name()}',
               user_id=user_id, kind='pos', commit=False, pos_session_id=session_obj.id)


def pos_uses(session_obj):
    if not session_obj or not session_obj.id:
        return []
    return (GiftUse.query.filter(GiftUse.pos_session_id == session_obj.id, GiftUse.kind.in_(('pos', 'pos_back')))
            .order_by(GiftUse.id).all())


def pos_gifts(session_obj):
    """[(gift, net value it paid on this bill)] in the order they were used."""
    out = {}
    for row in pos_uses(session_obj):
        gift, paid = out.get(row.gift_id, (row.gift, 0))
        out[row.gift_id] = (gift, paid + (row.amount or 0))
    return list(out.values())


def pos_gift_paid(session_obj):
    return int(round(sum(paid for _, paid in pos_gifts(session_obj))))


def settle_pos_return(session_obj, amount, note, user_id=None):
    """A return or exchange on a bill paid by gift card, settled on the gift.

    amount > 0: put value back on the gift(s) that paid the bill, newest first, never more
                than each one paid.
    amount < 0: the exchange costs more; take the difference from the gift(s) on the bill.
    Not committed: the caller commits with the return.
    """
    amount = int(round(float(amount or 0)))
    gifts = pos_gifts(session_obj)
    if not gifts:
        raise GiftError('No gift card paid this bill. Choose cash or card.')
    today = site_extras.now().date()
    if amount > 0:
        paid = sum(max(0, int(round(p))) for _, p in gifts)
        if amount > paid:
            raise GiftError(f'Only {paid:,} IQD of this bill was paid by gift card. Settle the rest in cash or card.')
        left = amount
        for gift, gift_paid in reversed(gifts):
            back = min(left, max(0, int(round(gift_paid))))
            if back <= 0:
                continue
            if gift.status == 'cancelled' or gift.is_expired(today):
                raise GiftError(f'{gift.code} has expired or was cancelled, so value cannot go back on it. Choose cash or card.')
            gift.balance = float(gift.balance or 0) + back
            if gift.status == 'used':
                gift.status = 'active'
            db.session.add(GiftUse(gift_id=gift.id, amount=-back, kind='pos_back', note=(note or '')[:200] or None,
                                   user_id=user_id, pos_session_id=session_obj.id))
            left -= back
            if left <= 0:
                break
        return amount
    if amount < 0:
        need = -amount
        usable = [g for g, _ in gifts if g.usable(today)]
        if sum(int(g.balance or 0) for g in usable) < need:
            raise GiftError('Not enough left on the gift card for this exchange. Take the difference in cash or card.')
        for gift in usable:
            take = min(need, int(gift.balance or 0))
            if take <= 0:
                continue
            use(gift, take, note=note, user_id=user_id, kind='pos', commit=False, pos_session_id=session_obj.id)
            need -= take
            if need <= 0:
                break
    return amount


# ---------------------------------------------------------------------------
# Expiry reminders
# ---------------------------------------------------------------------------
def remind_days():
    """(first, last): days before expiry for the two reminders (Website > Extras). 0 = that one is off."""
    return site_extras.number('x_gift_remind_first'), site_extras.number('x_gift_remind_last')


def remind_window():
    """How close to expiry a gift counts as "expiring soon" (the earlier reminder; 30 if both are off)."""
    return max(remind_days()) or 30


def expiring(days=None, today=None):
    """Gifts with value left that expire within `days` (not yet expired), soonest first."""
    from datetime import timedelta
    today = today or site_extras.now().date()
    days = remind_window() if days is None else days
    return (GiftCard.query.filter(GiftCard.status == 'active', GiftCard.balance > 0,
                                  GiftCard.expires_on >= today, GiftCard.expires_on <= today + timedelta(days=days))
            .order_by(GiftCard.expires_on, GiftCard.id).all())


def due_reminders(today=None):
    """[(gift, stage)] for gifts whose next reminder is due: stage 1 at the first reminder point,
    stage 2 at the last. A gift first seen inside the last point gets only that one, never two
    at once. Both points are set in Website > Extras (0 switches one off)."""
    today = today or site_extras.now().date()
    first, last = remind_days()
    if not (first or last):
        return []
    out = []
    for gift in expiring(max(first, last), today):
        left = gift.days_left(today)
        stage = 2 if last and left <= last else 1 if first and left <= first else 0
        if stage and (gift.reminder_stage or 0) < stage:
            out.append((gift, stage))
    return out


def push_text(gift, lang, today=None):
    """Title and body of the reminder sent to the person holding the gift, in their language."""
    from app.translations import get_translation

    def txt(key):
        return site_content.text(key, lang) or get_translation(key, lang)
    left = gift.days_left(today or site_extras.now().date())
    title = txt('ws_gift_remind_title_today') if left <= 0 else txt('ws_gift_remind_title').replace('{n}', str(left))
    body = (txt('ws_gift_remind_body').replace('{amount}', f'{int(gift.balance):,} IQD')
            .replace('{from}', gift.from_name).replace('{date}', gift.expires_on.strftime('%d/%m/%Y')))
    return title, body


def send_expiry_reminders(today=None):
    """Send each due reminder once: a push to the devices that asked for it on the gift page, and
    one note to the staff listing the gifts, so they can message buyers on WhatsApp.

    Returns {'gifts': n, 'pushed': n}. Run by the scheduler; safe to run again (stages are saved).
    """
    from flask import url_for
    from app.services.push_service import send_push_to_subscriptions, send_push_to_admins
    if not site_extras.flag('x_gifts_on'):
        return {'gifts': 0, 'pushed': 0}
    today = today or site_extras.now().date()
    due = due_reminders(today)
    pushed = 0
    for gift, stage in due:
        by_lang = {}
        for sub in gift.push_subscriptions:
            by_lang.setdefault(sub.lang or 'en', []).append(sub)
        for lang, subs in by_lang.items():
            title, body = push_text(gift, lang, today)
            try:
                url = url_for('gift.gift_page', token=gift.token)
            except RuntimeError:
                url = f'/gift/{gift.token}'
            pushed += send_push_to_subscriptions(subs, title, body, url)
        gift.reminder_stage = stage
    db.session.commit()
    if due:
        value = sum(int(g.balance or 0) for g, _ in due)
        title = f'{len(due)} gift card{"s" if len(due) != 1 else ""} expire soon'
        names = ', '.join(f'{g.number} ({g.days_left(today)}d)' for g, _ in due[:6]) + (' …' if len(due) > 6 else '')
        message = f'{value:,} IQD left on them: {names}. Remind the buyers.'
        try:
            from app.services.notify import notify_admins
            notify_admins(title=title, message=message, url='/admin/gifts?status=expiring', ntype='gift_expiring')
        except Exception as exc:
            db.session.rollback()
            print('Gift reminder notify error:', exc)
        send_push_to_admins(title, message, url='/admin/gifts?status=expiring')
    return {'gifts': len(due), 'pushed': pushed}


def whatsapp_reminder_url(gift, lang='en', today=None):
    """wa.me link to the buyer with a ready reminder, or None without a phone."""
    from urllib.parse import quote
    from app.translations import get_translation
    digits = _digits(gift.buyer_phone)
    if len(digits) < 7:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    elif digits.startswith('0'):
        digits = '964' + digits[1:]
    text = (site_content.text('ws_gift_remind_wa', lang) or get_translation('ws_gift_remind_wa', lang))
    text = (text.replace('{to}', gift.to_name).replace('{amount}', f'{int(gift.balance):,} IQD')
            .replace('{date}', gift.expires_on.strftime('%d/%m/%Y') if gift.expires_on else '')
            .replace('{code}', gift.code))
    return f'https://wa.me/{digits}?text={quote(text)}'


# ---------------------------------------------------------------------------
# Paying on the website (court bookings, the online store, lounge pre-orders)
# ---------------------------------------------------------------------------
ONLINE_ERRORS = {   # website text keys
    'locked': 'ws_gift_err_locked', 'wrong': 'ws_gift_err_wrong', 'unpaid': 'ws_gift_err_unpaid',
    'expired': 'ws_gift_err_expired', 'empty': 'ws_gift_err_empty', 'off': 'ws_gift_err_off',
}


def check_online(code_text, ip):
    """The gift behind a code typed on the website, or (None, website text key).

    Wrong codes count towards the same lock as card PINs (5 tries in 15 minutes per address and
    per gift), so codes cannot be guessed. The code is the secret: whoever has it can spend it,
    as at the till.
    """
    from app.services.card_auth import card_locked, card_failed
    if not site_extras.flag('x_gifts_on'):
        return None, ONLINE_ERRORS['off']
    ip_key = ('gift_ip', ip or '-')
    if card_locked(ip_key):
        return None, ONLINE_ERRORS['locked']
    gift = find(code_text)
    if gift is None or gift.status == 'cancelled':
        card_failed(ip_key)
        return None, ONLINE_ERRORS['wrong']
    if card_locked(('gift', gift.id)):
        return None, ONLINE_ERRORS['locked']
    if gift.status == 'unpaid':
        return None, ONLINE_ERRORS['unpaid']
    if gift.is_expired(site_extras.now().date()):
        return None, ONLINE_ERRORS['expired']
    if gift.status == 'used' or (gift.balance or 0) < 1:
        return None, ONLINE_ERRORS['empty']
    return gift, None


def pay_online(gift, amount, note, booking_id=None, order_id=None):
    """Take the whole amount from the gift for a website booking or order. Not committed: the caller
    commits it with the booking or order, so both happen or neither does."""
    return use(gift, amount, note=note, kind='online', commit=False, booking_id=booking_id, order_id=order_id)


def online_paid(booking_id=None, order_id=None):
    """[(gift, value it still holds on this booking or order)] for gifts that paid it online."""
    q = GiftUse.query.filter(GiftUse.kind.in_(('online', 'online_back')))
    q = q.filter(GiftUse.booking_id == booking_id) if booking_id else q.filter(GiftUse.order_id == order_id)
    out = {}
    for row in q.order_by(GiftUse.id).all():
        gift, paid = out.get(row.gift_id, (row.gift, 0))
        out[row.gift_id] = (gift, paid + float(row.amount or 0))
    return [(g, p) for g, p in out.values() if p >= 0.5]


def give_back_online(booking_id=None, order_id=None, reason='Cancelled', user_id=None, commit=False):
    """A booking or order paid by gift was cancelled: put its value back on the gift.

    A used-up gift opens again. A gift cancelled since then opens again with just this value (what
    was left at the time was already given back as money). An expired gift keeps its date: a
    manager can extend it. Returns the total put back.
    """
    total = 0
    for gift, paid in online_paid(booking_id, order_id):
        amount = int(round(paid))
        gift.balance = float(gift.balance or 0) + amount
        if gift.status in ('used', 'cancelled'):
            gift.status = 'active'
        what = f'booking #{booking_id}' if booking_id else f'order #{order_id}'
        db.session.add(GiftUse(gift_id=gift.id, amount=-amount, kind='online_back', booking_id=booking_id,
                               order_id=order_id, user_id=user_id, note=f'{reason}: {what}'[:200]))
        total += amount
    if commit:
        db.session.commit()
    return total


# ---------------------------------------------------------------------------
# Money for the reports
# ---------------------------------------------------------------------------
def money_report(start, end, today=None):
    """Gift card money between two datetimes, for the cash drawer and the monthly report.

    Selling a gift is money received but not revenue yet, like a card top-up: the revenue shows
    up when the gift pays a bill. A paid gift cancelled later gives back what was left on it, on
    the day it is cancelled, in cash or card as staff chose.
    """
    paid = GiftCard.query.filter(GiftCard.paid_at >= start, GiftCard.paid_at <= end).all()
    uses = GiftUse.query.filter(GiftUse.created_at >= start, GiftUse.created_at <= end).all()
    # Money given back: each refund row, the way staff gave it (else the way the gift was paid).
    # A paid gift cancelled before refund rows existed gave back its whole amount.
    back = [(u.method or u.gift.paid_method or 'cash', float(u.amount or 0)) for u in uses if u.kind == 'refund']
    refunded_ids = {u.gift_id for u in GiftUse.query.filter_by(kind='refund').all()}
    back += [(g.paid_method or 'cash', float(g.amount or 0)) for g in GiftCard.query.filter(
        GiftCard.cancelled_at >= start, GiftCard.cancelled_at <= end, GiftCard.paid_at.isnot(None)).all()
        if g.id not in refunded_ids]
    today = today or site_extras.now().date()
    expired = GiftCard.query.filter(GiftCard.status == 'active', GiftCard.balance > 0,
                                    GiftCard.expires_on >= start.date(), GiftCard.expires_on <= end.date(),
                                    GiftCard.expires_on < today).all()

    def by(rows, method):
        return sum(float(g.amount or 0) for g in rows if (g.paid_method or 'cash') == method)

    def back_by(method):
        return sum(amount for how, amount in back if how == method)

    out = {
        'sold': len(paid),
        'money_in': sum(float(g.amount or 0) for g in paid),
        'cash': by(paid, 'cash'), 'card': by(paid, 'card'),
        'refunded_count': len(back),
        'refunded': sum(amount for _, amount in back),
        'refunded_cash': back_by('cash'), 'refunded_card': back_by('card'),
        'used_till': sum(float(u.amount or 0) for u in uses if u.kind in ('pos', 'pos_back')),
        'used_counter': sum(float(u.amount or 0) for u in uses if u.kind in ('counter', 'undo')),
        'used_online': sum(float(u.amount or 0) for u in uses if u.kind in ('online', 'online_back')),
        'to_cards': sum(float(u.amount or 0) for u in uses if u.kind == 'card'),
        'expired_unused': sum(float(g.balance or 0) for g in expired),
    }
    out['net_in'] = out['money_in'] - out['refunded']
    out['net_cash'] = out['cash'] - out['refunded_cash']
    out['net_card'] = out['card'] - out['refunded_card']
    return out


def open_value(today=None):
    """What is still on gifts that can be used: value already paid for, owed in play and drinks."""
    today = today or site_extras.now().date()
    rows = GiftCard.query.filter(GiftCard.status == 'active', GiftCard.balance > 0).all()
    return sum(float(g.balance or 0) for g in rows if not g.is_expired(today))
