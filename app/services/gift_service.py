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


def use(gift, amount, note=None, user_id=None, kind='counter', member_id=None, commit=True, pos_session_id=None):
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
                  user_id=user_id, member_id=member_id, pos_session_id=pos_session_id)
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
    ms.post(member, 'bonus', credit_change=left, money_in=0, note=f'Gift card {gift.code} ({gift.number})',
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
