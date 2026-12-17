"""Gift cards: asked for on the website, paid at the club, used at the counter or put on a card.

Money is counted once: when staff mark the gift paid (Admin > Gift cards). Using it later only
moves value, like card credit being spent.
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


def use(gift, amount, note=None, user_id=None, kind='counter', member_id=None, commit=True):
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
                  user_id=user_id, member_id=member_id)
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


def cancel(gift):
    """Unpaid: just drop it. Paid and nothing taken from it (or all given back): the buyer gets the money back."""
    if gift.status == 'unpaid' or (gift.status == 'active' and gift.balance >= gift.amount):
        refund = gift.status == 'active'
        gift.status, gift.balance = 'cancelled', 0
        db.session.commit()
        return refund
    raise GiftError('A gift that has been used cannot be cancelled.')
