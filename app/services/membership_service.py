"""Membership cards: selling, credit, discounts, stamps and rewards.

Every change to a member's credit goes through `post()`, which writes a ledger row
and moves the balance in the same commit. Nothing else writes Member.balance.

Money vs credit
- money_in   cash or card the venue actually received (card sales, top-ups, renewals).
- credit     what the member can spend at Alpago. Spending credit is not new money:
             the POS bill or booking it pays for is where the revenue shows up.
- card fee   the part of a card sale or renewal that is the card's price and not credit
             (price minus included credit). It buys nothing later, so it is revenue the
             day it is paid: see card_fee() and card_fee_rows().
"""
import math
from datetime import date, datetime, timedelta

from app import db
from app.models.membership import Member, MembershipPlan, CardTransaction, LoyaltyReward, MemberOffer
from app.models.settings import Settings
from app.utils.formatting import format_hour


class CardError(ValueError):
    """A guest- or cashier-facing problem (no credit, wrong PIN, frozen card...)."""


# ---------------------------------------------------------------------------
# Finding a card
# ---------------------------------------------------------------------------
def phone_key(phone):
    digits = ''.join(ch for ch in (phone or '') if ch.isdigit())
    return digits[-9:]


def find_member(query):
    """By card code (with or without the ALP-M- prefix, any case), link token or phone number."""
    q = (query or '').strip()
    if not q:
        return None
    code = q.upper().replace(' ', '')
    if not code.startswith('ALP-M-'):
        code = 'ALP-M-' + code.replace('ALP-M', '').lstrip('-')
    m = Member.query.filter_by(card_number=code).first() or Member.query.filter_by(token=q).first()
    if m:
        return m
    key = nfc_key(q)
    if len(key) >= 4:   # an NFC tag, before the phone search (a tag number can look like a phone number)
        m = Member.query.filter_by(nfc_uid=key).first()
        if m:
            return m
    key = phone_key(q)
    if len(key) >= 7:
        for cand in Member.query.filter(Member.phone.like(f'%{key[-7:]}%')).all():
            if phone_key(cand.phone) == key:
                return cand
    return None


def default_plan():
    """The card a new member starts on: the lowest rung of the rank ladder (Silver)."""
    plan = (MembershipPlan.query.filter_by(is_active=True)
            .order_by(MembershipPlan.min_deposit, MembershipPlan.sort_order, MembershipPlan.id).first())
    if plan:
        return plan
    plan = MembershipPlan(name='Alpago Member', price=0, validity_days=365, style='espresso',
                          description='Credit to spend at Alpago, loyalty stamps and member offers.')
    db.session.add(plan)
    db.session.flush()
    return plan


# ---------------------------------------------------------------------------
# Ledger
# ---------------------------------------------------------------------------
def post(member, kind, credit_change=0, money_in=0, method=None, note=None, user_id=None,
         pos_session_id=None, booking_id=None, commit=True, order_id=None, refund_of_id=None):
    """Write one ledger row and move the balance with it."""
    credit_change = float(credit_change or 0)
    new_balance = round(float(member.balance or 0) + credit_change, 2)
    if new_balance < -0.005:
        raise CardError(f'Not enough credit. Balance: {int(member.balance or 0):,} IQD.')
    member.balance = new_balance
    tx = CardTransaction(member_id=member.id, kind=kind, credit_change=credit_change, balance_after=new_balance,
                         money_in=float(money_in or 0), method=method if money_in else None, note=(note or '')[:300] or None,
                         user_id=user_id, pos_session_id=pos_session_id, booking_id=booking_id,
                         order_id=order_id, refund_of_id=refund_of_id)
    db.session.add(tx)
    if commit:
        db.session.commit()
    return tx


def card_fee(tx):
    """Revenue in one ledger row: what a card sale or renewal took beyond the credit it loaded.

    A card that costs 25,000 and loads 10,000 credit earns 15,000 now; the 10,000 is counted
    later, when it is spent on a bill or booking. Top-ups, bonuses and spends earn nothing here.
    """
    if tx.kind not in ('purchase', 'renewal', 'replaced'):   # replaced: the fee for a new card after a lost one
        return 0.0
    return max(0.0, float(tx.money_in or 0) - max(0.0, float(tx.credit_change or 0)))


def card_fee_rows(start, end):
    """[(ledger row, fee)] for card sales, renewals and replacement fees between two datetimes, fee > 0 only."""
    rows = (CardTransaction.query
            .filter(CardTransaction.created_at >= start, CardTransaction.created_at <= end,
                    CardTransaction.kind.in_(('purchase', 'renewal', 'replaced')), CardTransaction.money_in > 0)
            .order_by(CardTransaction.created_at).all())
    return [(tx, fee) for tx in rows for fee in [card_fee(tx)] if fee > 0]


def _require_usable(member):
    if member.status == 'frozen':
        raise CardError('This card is frozen. Ask the venue to unfreeze it.')
    if member.is_expired:
        raise CardError(f'This card expired on {member.expires_on:%d %b %Y}. Renew it to use it again.')


def check_pin(member, pin):
    if member.has_pin and not member.check_pin(pin):
        raise CardError('Wrong card PIN.')


def sell_card(name, phone, plan=None, paid_method='cash', topup=0, topup_method='cash', pin=None,
              email=None, birthday=None, notes=None, user_id=None):
    """A guest buys a card: create the member, take the card price, load included credit and any first top-up."""
    plan = plan or default_plan()
    member = Member(name=name.strip()[:100], phone=phone.strip()[:20], plan_id=plan.id, email=email or None,
                    birthday=birthday, notes=notes or None, created_by=user_id,
                    expires_on=(date.today() + timedelta(days=plan.validity_days)) if plan.validity_days else None)
    if pin:
        member.set_pin(pin)
    db.session.add(member)
    db.session.flush()
    post(member, 'purchase', credit_change=plan.included_credit or 0, money_in=plan.price or 0, method=paid_method,
         note=f'Card sold: {plan.name}' + (f' (includes {plan.included_credit:,} IQD credit)' if plan.included_credit else ''),
         user_id=user_id, commit=False)
    db.session.commit()
    if topup and float(topup) > 0:
        top_up(member, float(topup), topup_method, user_id=user_id)
    return member


def top_up(member, amount, method='cash', user_id=None, note=None):
    """Guest pays cash/card for credit. A running top-up bonus offer adds extra credit."""
    amount = float(amount or 0)
    if amount <= 0:
        raise CardError('Enter the amount to add.')
    _require_usable(member)
    post(member, 'topup', credit_change=amount, money_in=amount, method=method, note=note or 'Top-up',
         user_id=user_id, commit=False)
    bonus_pct, offer = topup_bonus(member)
    bonus = int(round(amount * bonus_pct / 100)) if bonus_pct else 0
    if bonus:
        post(member, 'bonus', credit_change=bonus, note=f'{offer.title}: +{bonus_pct}% bonus', user_id=user_id, commit=False)
    db.session.flush()
    apply_rank(member, user_id=user_id)
    db.session.commit()
    return amount + bonus, bonus


# ---------------------------------------------------------------------------
# Rank ladder (Silver -> Gold -> Platinum): earned by money deposited
# ---------------------------------------------------------------------------
def deposited(member):
    """Money the member has put on the card with top-ups, all time. Bonus credit, the card price and
    corrections do not count, and spending does not lower it."""
    if not member or not member.id:
        return 0
    total = (db.session.query(db.func.coalesce(db.func.sum(CardTransaction.money_in), 0))
             .filter(CardTransaction.member_id == member.id, CardTransaction.kind == 'topup').scalar())
    return int(total or 0)


def ladder():
    """Card types on the ladder, lowest first (card types that are switched off are skipped)."""
    return (MembershipPlan.query.filter_by(is_active=True)
            .order_by(MembershipPlan.min_deposit, MembershipPlan.sort_order, MembershipPlan.id).all())


def earned_plan(member, total=None):
    total = deposited(member) if total is None else total
    best = None
    for plan in ladder():
        if (plan.min_deposit or 0) <= total:
            best = plan
    return best


def apply_rank(member, user_id=None, commit=False):
    """Move the member up to the highest tier their deposits have earned. Never moves anyone down.
    The card number, link, barcode and expiry stay the same. Returns the new plan, or None."""
    if not member or member.status == 'frozen':
        return None
    target = earned_plan(member)
    current = member.plan
    if not target or target.id == (current.id if current else None):
        return None
    if current and (target.min_deposit or 0) <= (current.min_deposit or 0):
        return None
    old = current.name if current else '-'
    member.plan_id = target.id
    member.plan = target
    post(member, 'rank', note=f'Moved up: {old} → {target.name}', user_id=user_id, commit=False)
    if commit:
        db.session.commit()
    return target


def apply_rank_all(user_id=None):
    """After the admin changes the ladder: promote everyone who now qualifies. Returns how many moved."""
    moved = sum(1 for m in Member.query.filter(Member.status != 'frozen').all() if apply_rank(m, user_id=user_id))
    db.session.commit()
    return moved


def next_rank(member):
    """(next_plan, still_to_deposit, percent_of_the_way) or (None, 0, 100) at the top."""
    total = deposited(member)
    cur = member.plan.min_deposit if member and member.plan else 0
    for plan in ladder():
        if (plan.min_deposit or 0) > max(total, cur or 0):
            start = cur or 0
            span = max(1, plan.min_deposit - start)
            pct = max(0, min(100, round((total - start) * 100 / span)))
            return plan, plan.min_deposit - total, pct
    return None, 0, 100


# ---------------------------------------------------------------------------
# Rank perks: how far ahead the card books online, and the monthly free hours / credit
# ---------------------------------------------------------------------------
def book_ahead_days(member):
    """Days ahead this card can book online. 0 on the card type = same as the website."""
    from app.routes.booking import BOOKING_DAYS_AHEAD
    days = int(member.plan.book_ahead_days or 0) if member and member.plan else 0
    return max(days, BOOKING_DAYS_AHEAD) if days else BOOKING_DAYS_AHEAD


def last_book_day(member, today=None):
    return (today or date.today()) + timedelta(days=book_ahead_days(member) - 1)


def grant_monthly_perks(member, today=None):
    """Give this month's free court hours and credit for the member's card type, once per calendar month.

    Safe to call often (card page, POS lookup, online booking, hourly job): the month is claimed with one
    conditional UPDATE, so two workers or two clicks cannot give it twice. Returns (hours, credit) given.
    """
    from sqlalchemy import update, or_
    plan = member.plan if member else None
    if not plan or not (plan.monthly_free_hours or plan.monthly_credit) or not member.can_use:
        return 0, 0
    month = (today or date.today()).strftime('%Y-%m')
    if member.perk_month == month:
        return 0, 0
    claimed = db.session.execute(
        update(Member).where(Member.id == member.id, or_(Member.perk_month.is_(None), Member.perk_month != month))
        .values(perk_month=month).execution_options(synchronize_session=False)).rowcount
    if claimed != 1:
        db.session.rollback()
        return 0, 0
    member.perk_month = month
    hours = int(plan.monthly_free_hours or 0)
    for _ in range(hours):
        db.session.add(LoyaltyReward(member_id=member.id, kind='court_hour', note=f'{plan.name} monthly perk · {month}'))
    credit = int(plan.monthly_credit or 0)
    if credit:
        # free credit: money_in stays 0 (not revenue) and it never counts towards a rank
        post(member, 'perk', credit_change=credit, note=f'{plan.name} monthly credit · {month}', commit=False)
    db.session.commit()
    return hours, credit


def grant_monthly_perks_all(today=None):
    plan_ids = [p.id for p in MembershipPlan.query.filter(
        (MembershipPlan.monthly_free_hours > 0) | (MembershipPlan.monthly_credit > 0)).all()]
    given = 0
    if plan_ids:
        for m in Member.query.filter(Member.plan_id.in_(plan_ids), Member.status == 'active').all():
            given += 1 if any(grant_monthly_perks(m, today)) else 0
    return given


# ---------------------------------------------------------------------------
# Inactive members: who hasn't been seen for a while
# ---------------------------------------------------------------------------
WINBACK_DEFAULT = ('Hi {name}, we miss you at {site}! Your card {card} has {balance} credit waiting. '
                   'Come and play this week: {link}')


def last_seen_map():
    """member_id -> last time they did something: paid or topped up, had a bill, or booked a court."""
    from sqlalchemy import func
    from app.models.pos_session import POSSession
    from app.models.booking import Booking
    seen = {}

    def keep(mid, when):
        if mid and when and (mid not in seen or when > seen[mid]):
            seen[mid] = when
    for mid, when in db.session.query(CardTransaction.member_id, func.max(CardTransaction.created_at)) \
            .filter(CardTransaction.kind.in_(('spend', 'topup', 'purchase', 'renewal'))) \
            .group_by(CardTransaction.member_id):
        keep(mid, when)
    for mid, when in db.session.query(POSSession.member_id, func.max(POSSession.start_time)) \
            .filter(POSSession.member_id.isnot(None)).group_by(POSSession.member_id):
        keep(mid, when)
    for mid, day in db.session.query(Booking.member_id, func.max(Booking.date)) \
            .filter(Booking.member_id.isnot(None), Booking.status.notin_(('cancelled', 'rejected'))) \
            .group_by(Booking.member_id):
        if day:
            keep(mid, datetime.combine(day, datetime.min.time()))
    return seen


def inactive_members(days=30, now=None):
    """Active or expired cards (not deactivated) with no activity for `days` or more, longest gone first."""
    now = now or datetime.now()
    seen = last_seen_map()
    rows = []
    for m in Member.query.filter(Member.status == 'active').all():
        last = seen.get(m.id) or m.created_at
        if last and last > now:     # a booking in the future counts as active
            continue
        gone = (now - last).days if last else 9999
        if gone >= days:
            rows.append({'member': m, 'last': last, 'days': gone})
    rows.sort(key=lambda r: -r['days'])
    return rows


def winback_text(member, template, link, site='Alpago'):
    from app.utils.formatting import format_iqd
    return ((template or WINBACK_DEFAULT).replace('{name}', member.first_name).replace('{site}', site)
            .replace('{card}', member.card_number).replace('{balance}', format_iqd(int(member.balance or 0)))
            .replace('{link}', link))


def plan_perks(plan):
    """The perks lines staff typed on the card type (one per line)."""
    return [ln.strip(' -•\t') for ln in (plan.perks or '').splitlines() if ln.strip(' -•\t')] if plan else []


def rank_info(member):
    """Everything the pages show about the member's rank: card, deposits so far, next card and how far."""
    nxt, remaining, pct = next_rank(member)
    return {'plan': member.plan.name if member.plan else None, 'deposited': deposited(member),
            'next': nxt.name if nxt else None, 'remaining': int(remaining), 'pct': pct}


def adjust(member, amount, note, user_id=None):
    amount = float(amount or 0)
    if not amount:
        raise CardError('Enter a positive or negative amount.')
    if not (note or '').strip():
        raise CardError('Write a reason for the correction.')
    return post(member, 'adjust', credit_change=amount, note=note.strip(), user_id=user_id)


def renew(member, method='cash', user_id=None):
    plan = member.plan or default_plan()
    start = max(date.today(), member.expires_on or date.today())
    member.expires_on = start + timedelta(days=plan.validity_days) if plan.validity_days else None
    member.reminder_stage = 0                     # a new end date: its reminders start again
    if member.status == 'frozen':
        member.status = 'active'
    post(member, 'renewal', credit_change=plan.included_credit or 0, money_in=plan.price or 0, method=method,
         note=f'Renewed: {plan.name}' + (f' until {member.expires_on:%d %b %Y}' if member.expires_on else ''),
         user_id=user_id)


def spend(member, amount, note, pin=None, check_pin_now=True, pos_session_id=None, booking_id=None, user_id=None,
          commit=True, order_id=None):
    amount = float(amount or 0)
    if amount <= 0:
        return None
    _require_usable(member)
    if check_pin_now:
        check_pin(member, pin)
    if amount > float(member.balance or 0) + 0.005:
        raise CardError(f'Not enough credit: {int(member.balance or 0):,} IQD on the card, {int(amount):,} IQD needed.')
    return post(member, 'spend', credit_change=-amount, note=note, pos_session_id=pos_session_id,
                booking_id=booking_id, user_id=user_id, commit=commit, order_id=order_id)


# ---------------------------------------------------------------------------
# Refunds: give back a charge (all or part), or pay credit back in cash
# ---------------------------------------------------------------------------
def order_credit_paid(order_id):
    """Credit still held for a store order: what was taken minus what was already given back."""
    rows = CardTransaction.query.filter_by(order_id=order_id).filter(CardTransaction.kind.in_(('spend', 'refund'))).all()
    return max(0.0, -sum(float(t.credit_change or 0) for t in rows))


def refundable(tx):
    """How much of this card charge can still go back to the card.

    Capped by what is still held for the same bill, booking or store order, so a manual refund and a
    POS return / booking cancellation / order cancellation can never give the same money back twice.
    """
    if not tx or tx.kind != 'spend':
        return 0.0
    from sqlalchemy import func
    given = db.session.query(func.coalesce(func.sum(CardTransaction.credit_change), 0)) \
        .filter(CardTransaction.refund_of_id == tx.id).scalar() or 0
    left = -float(tx.credit_change or 0) - float(given)
    if tx.booking_id:
        from app.models.booking import Booking
        b = db.session.get(Booking, tx.booking_id)
        left = min(left, float(b.paid_from_credit or 0) if b else 0)
    if tx.pos_session_id:
        from app.models.pos_session import POSSession
        s = db.session.get(POSSession, tx.pos_session_id)
        left = min(left, pos_credit_paid(s) if s else 0)
    if tx.order_id:
        left = min(left, order_credit_paid(tx.order_id))
    return max(0.0, round(left, 2))


def refund_charge(tx, amount=None, reason=None, user_id=None):
    """Put all or part of a card charge back on the card."""
    left = refundable(tx)
    amount = left if amount in (None, '', 0) else float(amount)
    if amount <= 0:
        raise CardError('Enter the amount to refund.')
    if amount > left + 0.005:
        raise CardError(f'Only {int(left):,} IQD of this charge can still be refunded.')
    member = db.session.get(Member, tx.member_id)
    note = f'Refund: {(reason or "").strip() or (tx.note or "charge")}'[:300]
    row = post(member, 'refund', credit_change=amount, note=note, user_id=user_id, refund_of_id=tx.id,
               booking_id=tx.booking_id, pos_session_id=tx.pos_session_id, order_id=tx.order_id, commit=False)
    if tx.booking_id:
        from app.models.booking import Booking
        b = db.session.get(Booking, tx.booking_id)
        if b:
            b.paid_from_credit = max(0, float(b.paid_from_credit or 0) - amount)
    db.session.commit()
    return row


def pay_out(member, amount, method='cash', reason=None, user_id=None):
    """The guest takes credit back as money: the card goes down and so does the money taken."""
    amount = float(amount or 0)
    if amount <= 0:
        raise CardError('Enter the amount to pay back.')
    if amount > float(member.balance or 0) + 0.005:
        raise CardError(f'The card only has {int(member.balance or 0):,} IQD.')
    if not (reason or '').strip():
        raise CardError('Write a reason for paying back.')
    return post(member, 'payout', credit_change=-amount, money_in=-amount, method=method or 'cash',
                note=f'Paid back: {reason.strip()}'[:300], user_id=user_id)


# ---------------------------------------------------------------------------
# NFC: a tag or plastic card tapped on a reader that types its number (like a barcode scanner)
# ---------------------------------------------------------------------------
def nfc_key(raw):
    return ''.join(ch for ch in (raw or '').upper() if ch.isalnum())[:64]


def link_nfc(member, raw):
    key = nfc_key(raw)
    if len(key) < 4:
        raise CardError('Tap the NFC tag on the reader so its number is filled in.')
    other = Member.query.filter(Member.nfc_uid == key, Member.id != member.id).first()
    if other:
        raise CardError(f'This tag is already linked to {other.name} ({other.card_number}). Remove it there first.')
    member.nfc_uid = key
    db.session.commit()
    return key


# ---------------------------------------------------------------------------
# Offers and discounts (the best one wins; they do not stack)
# ---------------------------------------------------------------------------
def running_offers(member=None):
    offers = [o for o in MemberOffer.query.order_by(MemberOffer.id.desc()).all() if o.is_running]
    if member is not None:
        offers = [o for o in offers if o.applies_to(member)]
    return offers


def _best(member, kind, plan_value=0):
    best_pct, best_offer = int(plan_value or 0), None
    for o in running_offers(member):
        if o.kind == kind and int(o.value or 0) > best_pct:
            best_pct, best_offer = int(o.value), o
    return max(0, min(100, best_pct)), best_offer


def court_discount(member):
    if not member or not member.can_use:
        return 0, None
    return _best(member, 'court_discount', member.plan.court_discount if member.plan else 0)


def lounge_discount(member):
    if not member or not member.can_use:
        return 0, None
    return _best(member, 'lounge_discount', member.plan.lounge_discount if member.plan else 0)


def topup_bonus(member):
    return _best(member, 'topup_bonus', 0)


# ---------------------------------------------------------------------------
# Loyalty stamps
# ---------------------------------------------------------------------------
def settings():
    return Settings.query.first() or Settings()


def add_court_stamp(member, note='', booking_id=None, pos_session_id=None):
    s = settings()
    if not s.loyalty_court_on or not member:
        return None
    member.court_stamps = int(member.court_stamps or 0) + 1
    reward = None
    target = max(1, int(s.loyalty_court_target or 5))
    if member.court_stamps >= target:
        member.court_stamps -= target
        reward = LoyaltyReward(member_id=member.id, kind='court_hour',
                               note=f'{target} paid bookings' + (f' · {note}' if note else ''))
        db.session.add(reward)
    db.session.commit()
    return reward


def remove_court_stamp(member):
    if member and (member.court_stamps or 0) > 0:
        member.court_stamps -= 1
        db.session.commit()


def add_lounge_stamps(member, spent, pos_session_id=None):
    """One stamp for every `loyalty_lounge_spend` IQD on a paid bill. Returns (stamps, credit_reward)."""
    s = settings()
    if not s.loyalty_lounge_on or not member or not spent:
        return 0, 0
    per = max(1, int(s.loyalty_lounge_spend or 20000))
    stamps = int(float(spent) // per)
    if not stamps:
        return 0, 0
    member.lounge_stamps = int(member.lounge_stamps or 0) + stamps
    target = max(1, int(s.loyalty_lounge_target or 5))
    reward_total = 0
    while member.lounge_stamps >= target:
        member.lounge_stamps -= target
        value = int(s.loyalty_lounge_reward or 0)
        if value:
            post(member, 'reward', credit_change=value, note=f'Lounge reward: {target} stamps',
                 pos_session_id=pos_session_id, commit=False)
            reward_total += value
    db.session.commit()
    return stamps, reward_total


def court_progress(member):
    s = settings()
    target = max(1, int(s.loyalty_court_target or 5))
    return {'on': bool(s.loyalty_court_on), 'have': int(member.court_stamps or 0), 'target': target}


def lounge_progress(member):
    s = settings()
    return {'on': bool(s.loyalty_lounge_on), 'have': int(member.lounge_stamps or 0),
            'target': max(1, int(s.loyalty_lounge_target or 5)), 'per': int(s.loyalty_lounge_spend or 20000),
            'reward': int(s.loyalty_lounge_reward or 0)}


# ---------------------------------------------------------------------------
# POS: what a member saves on a bill, and what happens once it is paid
# ---------------------------------------------------------------------------
def pos_member_discount(session, member, use_free_hour=False, hour_price=0):
    """(discount_amount, note, reward_to_use) for a bill with a card attached.

    Court discount and the free-hour reward apply to court time only (not gaming
    stations); the lounge discount applies to products on any bill.
    """
    if not member or not member.can_use:
        return 0, '', None
    is_court = session.session_type == 'stadium'
    play = max(0.0, float(session.play_time_price or 0) - float(session.auto_discount or 0)) if is_court else 0.0
    products = float(session.get_orders_total() or 0)
    parts, total = [], 0.0
    reward = None
    if use_free_hour and play > 0:
        rewards = member.available_rewards('court_hour')
        if rewards:
            reward = rewards[0]
            free = min(play, float(hour_price or 0) or play)
            total += free
            play -= free
            parts.append(f'Free hour {int(free):,}')
    cpct, _ = court_discount(member)
    if cpct and play > 0:
        d = round(play * cpct / 100)
        total += d
        parts.append(f'Court -{cpct}%')
    lpct, _ = lounge_discount(member)
    if lpct and products > 0:
        d = round(products * lpct / 100)
        total += d
        parts.append(f'Lounge -{lpct}%')
    return int(round(total)), ('Member: ' + ', '.join(parts)) if parts else '', reward


def after_pos_payment(session, member, reward=None):
    """Stamps and reward bookkeeping once a POS bill with a card is paid."""
    if not member:
        return {}
    out = {}
    if reward is not None:
        reward.status = 'used'
        reward.used_at = datetime.utcnow()
        reward.pos_session_id = session.id
        db.session.commit()
    # Court stamp: a paid court session of an hour or more (a prepaid online booking was stamped when booked).
    if session.session_type == 'stadium' and not session.prepaid_booking_id and reward is None \
            and (session.play_time_minutes or 0) >= 60 and float(session.total_amount or 0) > 0:
        r = add_court_stamp(member, note=f'POS #{session.id}', pos_session_id=session.id)
        out['court_stamp'] = True
        out['court_reward'] = bool(r)
    # Lounge stamps: on what the guest actually paid for products.
    products = float(session.get_orders_total() or 0)
    if products > 0:
        lpct, _ = lounge_discount(member)
        paid_products = products * (1 - lpct / 100)
        stamps, reward_credit = add_lounge_stamps(member, paid_products, pos_session_id=session.id)
        out['lounge_stamps'] = stamps
        out['lounge_reward'] = reward_credit
    return out


def pos_summary(member):
    """What the cashier needs to see about an attached card."""
    if not member:
        return None
    return {'id': member.id, 'name': member.name, 'phone': member.phone, 'card_number': member.card_number,
            'balance': int(member.balance or 0), 'status': member.display_status, 'can_use': member.can_use,
            'has_pin': member.has_pin, 'plan': member.plan.name if member.plan else None,
            'free_hours': len(member.available_rewards('court_hour')),
            'court_pct': court_discount(member)[0], 'lounge_pct': lounge_discount(member)[0],
            'expires_on': member.expires_on.strftime('%d %b %Y') if member.expires_on else None,
            'rank': rank_info(member)}


# ---------------------------------------------------------------------------
# POS: a court booking the member already paid online with card credit
# ---------------------------------------------------------------------------
PREPAID_GRACE_MINUTES = 10   # overtime past a prepaid booking that is not charged


def prepaid_booking_for(session, member):
    """The member's credit-paid booking on this court that this session is playing, if any.

    Matches a confirmed member booking on the same court whose time is around the
    session start (up to an hour early, any time before the booking ends), not yet
    linked to another POS bill.
    """
    from app.models.booking import Booking
    from app.models.pos_session import POSSession
    from app.services.slots import booking_span
    if not member or session.session_type != 'stadium' or not session.stadium_id:
        return None
    started = session.start_time or datetime.now()
    taken = {sid for (sid,) in db.session.query(POSSession.prepaid_booking_id)
             .filter(POSSession.prepaid_booking_id.isnot(None), POSSession.id != session.id).all()}
    best, best_gap = None, None
    for b in Booking.query.filter(Booking.member_id == member.id, Booking.stadium_id == session.stadium_id,
                                  Booking.status == 'confirmed',
                                  Booking.date.between(started.date() - timedelta(days=1),
                                                       started.date() + timedelta(days=1))).all():
        if b.id in taken:
            continue
        start, end = booking_span(b)
        if start - timedelta(hours=1) <= started < end:
            gap = abs((start - started).total_seconds())
            if best is None or gap < best_gap:
                best, best_gap = b, gap
    return best


def prepaid_hours(session):
    booking = session.prepaid_booking if session.prepaid_booking_id else None
    return max(0, int(booking.duration_hours or 0)) if booking else 0


def billable_hours(minutes, prepaid=0):
    """Hours to charge: at least one, rounded up; prepaid hours (plus a short grace) come off."""
    minutes = max(0, int(minutes or 0))
    if not prepaid:
        return max(1, int(math.ceil(minutes / 60.0)))
    extra = minutes - prepaid * 60
    if extra <= PREPAID_GRACE_MINUTES:
        return 0
    return int(math.ceil(extra / 60.0))


# ---------------------------------------------------------------------------
# POS: paying with card credit
# ---------------------------------------------------------------------------
def check_pos_credit(member, amount, pin=None):
    """Raise CardError unless the card can pay `amount` now (usable, PIN, enough credit)."""
    amount = float(amount or 0)
    if not member:
        raise CardError('Attach a membership card to pay with card credit.')
    _require_usable(member)
    check_pin(member, pin)
    if amount > float(member.balance or 0) + 0.005:
        raise CardError(f'Not enough credit: {int(member.balance or 0):,} IQD on the card, {int(amount):,} IQD needed.')


def pos_credit_paid(session):
    """Credit taken from the card for this POS bill (spends minus refunds already posted)."""
    rows = CardTransaction.query.filter_by(pos_session_id=session.id).filter(
        CardTransaction.kind.in_(('spend', 'refund'))).all()
    return -sum(float(t.credit_change or 0) for t in rows)


def refund_pos_credit(session, amount, note, user_id=None, commit=False):
    """Put money from a POS bill back on its card (returns, exchanges)."""
    member = db.session.get(Member, session.member_id) if session.member_id else None
    amount = float(amount or 0)
    if not member or not amount:
        return None
    if amount > 0:
        return post(member, 'refund', credit_change=amount, note=note, pos_session_id=session.id,
                    user_id=user_id, commit=commit)
    return post(member, 'spend', credit_change=amount, note=note, pos_session_id=session.id,
                user_id=user_id, commit=commit)


# ---------------------------------------------------------------------------
# Online booking with card credit
# ---------------------------------------------------------------------------
def booking_quote(member, stadium, start_hour, hours, use_free_hour=False):
    """Price of an online booking for a member: court price, happy hour, member discount, free hour."""
    from app.services.slots import quote, court_price
    s = settings()
    rate = court_price(stadium, s)
    original, final, happy, _ = quote(start_hour, hours, s, rate)
    cpct, offer = court_discount(member)
    free = 0
    if use_free_hour and member.available_rewards('court_hour'):
        free = min(final, rate)
    after_free = final - free
    member_off = int(round(after_free * cpct / 100)) if cpct else 0
    total = max(0, int(after_free - member_off))
    return {'rate': rate, 'original': int(original), 'happy_hour': int(happy), 'free_hour': int(free),
            'member_discount': member_off, 'member_pct': cpct, 'offer': offer.title if offer else None,
            'total': total}


def refund_booking(booking, reason='Booking cancelled'):
    """Give back the credit a booking was paid with, its free hour and its stamp."""
    if not booking or not booking.member_id:
        return 0
    member = db.session.get(Member, booking.member_id)
    if not member:
        return 0
    amount = float(booking.paid_from_credit or 0)
    if amount > 0:
        post(member, 'refund', credit_change=amount, note=f'{reason}: {booking.code}', booking_id=booking.id, commit=False)
        booking.paid_from_credit = 0
    reward = LoyaltyReward.query.filter_by(booking_id=booking.id, status='used').first()
    if reward:
        reward.status = 'available'
        reward.used_at = None
        reward.booking_id = None
    elif amount > 0:
        remove_court_stamp(member)
    db.session.commit()
    return amount


def book_with_card(member, stadium, day, start_hour, hours, pin=None, use_free_hour=False, notes=None):
    """Book a court online and pay it from card credit. Returns the confirmed Booking."""
    from app.models.booking import Booking
    from app.services.slots import slot_start, slot_problem
    from app.utils.hours import venue_hours
    s = settings()
    if not s.member_online_booking:
        raise CardError('Online booking with the card is switched off. Please call the venue.')
    _require_usable(member)
    check_pin(member, pin)
    grant_monthly_perks(member)
    if day and day > last_book_day(member):
        raise CardError(f'Your card can book up to {book_ahead_days(member)} days ahead.')
    hours = max(1, min(4, int(hours or 1)))
    start_hour = int(start_hour) % 24
    if start_hour not in venue_hours(s):
        raise CardError('Choose a time inside opening hours.')
    if not stadium or not stadium.is_active or not stadium.show_in_booking:
        raise CardError('Choose a court.')
    start = slot_start(day, start_hour, s)
    if start < datetime.now().replace(minute=0, second=0, microsecond=0):
        raise CardError('That time has already passed.')
    problem = slot_problem(stadium.id, start, hours)
    if problem:
        raise CardError('That court is closed at that time.' if problem[0] == 'closed' else 'That time is already booked.')
    q = booking_quote(member, stadium, start_hour, hours, use_free_hour=use_free_hour)
    end = start + timedelta(hours=hours)
    booking = Booking(stadium_id=stadium.id, customer_name=member.name, customer_phone=member.phone,
                      customer_email=member.email or '', date=start.date(), start_time=start.time(), end_time=end.time(),
                      duration_hours=hours, original_price=q['original'],
                      discount_percentage=q['member_pct'], discount_amount=q['original'] - q['total'],
                      final_price=q['total'], status='confirmed', source='member', member_id=member.id,
                      paid_from_credit=q['total'], confirmed_at=datetime.utcnow(),
                      notes=(f'Paid with card {member.card_number}' + (f'\n{notes}' if notes else '')))
    db.session.add(booking)
    db.session.flush()
    if q['total'] > 0:
        spend(member, q['total'], note=f'Court booking {booking.code} · {stadium.name} {day:%d %b} {format_hour(start_hour)}',
              check_pin_now=False, booking_id=booking.id, commit=False)
    reward = None
    if q['free_hour']:
        reward = member.available_rewards('court_hour')[0]
        reward.status, reward.used_at, reward.booking_id = 'used', datetime.utcnow(), booking.id
    db.session.commit()
    if reward is None and q['total'] > 0:
        add_court_stamp(member, note=booking.code, booking_id=booking.id)
    try:
        from app.services.waitlist_service import mark_booked
        mark_booked(booking)
    except Exception as exc:
        print('Waitlist update error:', exc)
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Member booking (paid with card)',
                      message=f'{member.name} · {stadium.name} · {day:%d %b} {format_hour(start_hour)} · {q["total"]:,} IQD',
                      url=f'/admin/booking/{booking.id}', ntype='booking_created')
    except Exception as exc:
        print('Notify error:', exc)
    return booking


# ---------------------------------------------------------------------------
# Expiry reminders: before a card expires, its holder hears about it (push) and staff are told
# (a note listing the cards, a WhatsApp button per member in Admin > Members > Expiring soon).
# ---------------------------------------------------------------------------
def card_remind_days():
    """(first, last) days before expiry; 0 switches that reminder off (Admin > Website > Extras)."""
    from app.services import site_extras
    return site_extras.number('x_card_remind_first'), site_extras.number('x_card_remind_last')


def card_remind_window():
    return max(card_remind_days()) or 30


def expiring_cards(days=None, today=None):
    """Active cards with an end date from today to `days` ahead, soonest first."""
    from app.services import site_extras
    today = today or site_extras.now().date()
    days = card_remind_window() if days is None else days
    return (Member.query.filter(Member.status == 'active', Member.expires_on.isnot(None),
                                Member.expires_on >= today, Member.expires_on <= today + timedelta(days=days))
            .order_by(Member.expires_on, Member.id).all())


def due_card_reminders(today=None):
    """[(member, stage)] for cards whose next reminder is due. Stage 1 = first, 2 = last."""
    first, last = card_remind_days()
    if not (first or last):
        return []
    out = []
    for member in expiring_cards(max(first, last), today):
        left = member.days_left(today)
        stage = 2 if last and left <= last else 1 if first and left <= first else 0
        if stage and (member.reminder_stage or 0) < stage:
            out.append((member, stage))
    return out


def _txt(key, lang):
    from app.services import site_content
    from app.translations import get_translation
    return site_content.text(key, lang) or get_translation(key, lang)


def card_push_text(member, lang, today=None):
    from app.services import site_extras
    left = member.days_left(today or site_extras.now().date())
    title = _txt('card_remind_title_today', lang) if left <= 0 else _txt('card_remind_title', lang).replace('{n}', str(left))
    body = (_txt('card_remind_body', lang).replace('{balance}', f'{int(member.balance or 0):,} IQD')
            .replace('{date}', member.expires_on.strftime('%d/%m/%Y')))
    return title, body


def send_card_expiry_reminders(today=None):
    """Send each due reminder once: a push to the devices that asked on the card page, and one note
    to the staff listing the cards. Returns {'cards': n, 'pushed': n}; safe to run again."""
    from flask import url_for
    from app.services import site_extras
    from app.services.push_service import send_push_to_subscriptions, send_push_to_admins
    s = settings()
    if not s.module_on('members'):
        return {'cards': 0, 'pushed': 0}
    today = today or site_extras.now().date()
    due = due_card_reminders(today)
    pushed = 0
    for member, stage in due:
        by_lang = {}
        for sub in member.push_subscriptions:
            by_lang.setdefault(sub.lang or 'en', []).append(sub)
        for lang, subs in by_lang.items():
            title, body = card_push_text(member, lang, today)
            try:
                url = url_for('public.card', token=member.token)
            except RuntimeError:
                url = f'/card/{member.token}'
            pushed += send_push_to_subscriptions(subs, title, body, url)
        member.reminder_stage = stage
    db.session.commit()
    if due:
        title = f'{len(due)} membership card{"s" if len(due) != 1 else ""} expire soon'
        names = ', '.join(f'{m.name} ({m.days_left(today)}d)' for m, _ in due[:6]) + (' …' if len(due) > 6 else '')
        message = f'{names}. Remind them to renew.'
        try:
            from app.services.notify import notify_admins
            notify_admins(title=title, message=message, url='/admin/members?status=expiring', ntype='card_expiring')
        except Exception as exc:
            db.session.rollback()
            print('Card reminder notify error:', exc)
        send_push_to_admins(title, message, url='/admin/members?status=expiring')
    return {'cards': len(due), 'pushed': pushed}


def card_whatsapp_reminder_url(member, lang='en', link=''):
    """wa.me link to the member with a ready reminder, or None without a usable phone."""
    from urllib.parse import quote
    digits = ''.join(ch for ch in (member.phone or '') if ch.isdigit())
    if len(digits) < 7 or not member.expires_on:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    elif digits.startswith('0'):
        digits = '964' + digits[1:]
    text = (_txt('card_remind_wa', lang).replace('{name}', member.first_name or member.name)
            .replace('{date}', member.expires_on.strftime('%d/%m/%Y'))
            .replace('{balance}', f'{int(member.balance or 0):,} IQD').replace('{link}', link))
    return f'https://wa.me/{digits}?text={quote(text)}'


# ---------------------------------------------------------------------------
# Receipts: one printed slip per counter event (card sale, top-up, renewal, pay-out, replacement)
# ---------------------------------------------------------------------------
RECEIPT_KINDS = ('purchase', 'topup', 'renewal', 'payout', 'replaced')


def receipt_rows(tx):
    """The ledger rows one receipt covers: the main row and the rows the same action wrote right
    after it (a card sale's first top-up, a top-up bonus, a move up a rank). None if no receipt."""
    if tx is None or tx.kind not in RECEIPT_KINDS:
        return None
    rows = [tx]
    follow = {'purchase': ('topup', 'bonus', 'rank'), 'topup': ('bonus', 'rank')}.get(tx.kind, ())
    if follow:
        later = (CardTransaction.query.filter(CardTransaction.member_id == tx.member_id, CardTransaction.id > tx.id)
                 .order_by(CardTransaction.id).limit(4).all())
        for row in later:
            close = tx.created_at and row.created_at and abs((row.created_at - tx.created_at).total_seconds()) <= 60
            if row.kind not in follow or not close or row.user_id != tx.user_id:
                break
            if row.kind == 'topup' and any(r.kind == 'topup' for r in rows):
                break
            rows.append(row)
    return rows


def last_receipt(member, kinds=RECEIPT_KINDS):
    """The newest ledger row of this card that has a receipt (for "print" right after an action)."""
    return (CardTransaction.query.filter(CardTransaction.member_id == member.id, CardTransaction.kind.in_(kinds))
            .order_by(CardTransaction.id.desc()).first())


# ---------------------------------------------------------------------------
# A lost card: a new number and link for the same member, with everything on it
# ---------------------------------------------------------------------------
def replace_card(member, reason, fee=0, method='cash', user_id=None):
    """Give the member a new card number and private link. Balance, stamps, rewards, rank and end
    date stay; the old number, old link and NFC tag stop working. An optional fee is taken.
    Returns the old card number."""
    from app.models.membership import _new_card_number
    reason = (reason or '').strip()
    if len(reason) < 3:
        raise CardError('Write why the card is replaced (for example: lost, stolen, broken).')
    fee = float(fee or 0)
    if fee < 0 or fee > 1000000:
        raise CardError('Enter a fee of 0 or more.')
    old = member.card_number
    member.card_number = _new_card_number()
    member.rotate_token()
    member.nfc_uid = None
    post(member, 'replaced', credit_change=0, money_in=fee, method=method if method in ('cash', 'card') else 'cash',
         note=f'New card {member.card_number} for lost card {old}: {reason}'[:300], user_id=user_id)
    return old


def replaced_by(query):
    """The member whose old, replaced card number this is (to tell staff the card was reported lost)."""
    code = (query or '').strip().upper().replace(' ', '')
    if not code:
        return None
    if not code.startswith('ALP-M-'):
        code = 'ALP-M-' + code.replace('ALP-M', '').lstrip('-')
    if len(code) < 12:
        return None
    tx = (CardTransaction.query.filter(CardTransaction.kind == 'replaced', CardTransaction.note.like(f'% lost card {code}:%'))
          .order_by(CardTransaction.id.desc()).first())
    return tx.member if tx else None


# ---------------------------------------------------------------------------
# Forgotten PIN: staff send a one-time link to the member's own phone; the member picks a new PIN.
# Staff never see it, and the link works once, for a short time.
# ---------------------------------------------------------------------------
PIN_RESET_MINUTES = 60


def _reset_hash(raw):
    import hashlib
    return hashlib.sha256((raw or '').encode()).hexdigest()


def make_pin_reset(member, minutes=PIN_RESET_MINUTES):
    """A new one-time reset key for this card (any older one stops working). Returns the raw key."""
    import secrets
    raw = secrets.token_urlsafe(24)
    member.pin_reset_hash = _reset_hash(raw)
    member.pin_reset_until = datetime.now() + timedelta(minutes=minutes)
    db.session.commit()
    return raw


def pin_reset_ok(member, raw):
    import hmac
    return bool(member and raw and member.pin_reset_hash and member.pin_reset_until
                and member.pin_reset_until >= datetime.now()
                and hmac.compare_digest(member.pin_reset_hash, _reset_hash(raw)))


def use_pin_reset(member, raw, pin, pin_again):
    """Set the PIN the member chose and spend the link. CardError carries a text key saying what is wrong."""
    if not pin_reset_ok(member, raw):
        raise CardError('pin_link_expired')
    pin, pin_again = (pin or '').strip(), (pin_again or '').strip()
    if not pin.isdigit() or not 4 <= len(pin) <= 6:
        raise CardError('pin_err_digits')
    if pin != pin_again:
        raise CardError('pin_err_same')
    if len(set(pin)) == 1 or pin in '0123456789' or pin in '9876543210':
        raise CardError('pin_err_easy')
    member.set_pin(pin)
    member.pin_reset_hash = member.pin_reset_until = None
    db.session.commit()
    from app.services import card_auth
    card_auth._CARD_FAILS.pop(('card', member.id), None)   # wrong tries before the reset no longer count
    return True


def pin_reset_whatsapp_url(member, link, lang='en'):
    """wa.me link to the member's phone with the reset link, or None without a usable phone."""
    from urllib.parse import quote
    digits = ''.join(ch for ch in (member.phone or '') if ch.isdigit())
    if len(digits) < 7:
        return None
    if digits.startswith('00'):
        digits = digits[2:]
    elif digits.startswith('0'):
        digits = '964' + digits[1:]
    text = (_txt('pin_reset_wa', lang).replace('{name}', member.first_name or member.name).replace('{link}', link)
            .replace('{minutes}', str(PIN_RESET_MINUTES)))
    return f'https://wa.me/{digits}?text={quote(text)}'
