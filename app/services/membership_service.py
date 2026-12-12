"""Membership cards: selling, credit, discounts, stamps and rewards.

Every change to a member's credit goes through `post()`, which writes a ledger row
and moves the balance in the same commit. Nothing else writes Member.balance.

Money vs credit
- money_in   cash or card the venue actually received (card sales, top-ups, renewals).
- credit     what the member can spend at Alpago. Spending credit is not new money:
             the POS bill or booking it pays for is where the revenue shows up.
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
    key = phone_key(q)
    if len(key) >= 7:
        for cand in Member.query.filter(Member.phone.like(f'%{key[-7:]}%')).all():
            if phone_key(cand.phone) == key:
                return cand
    return None


def default_plan():
    plan = MembershipPlan.query.filter_by(is_active=True).order_by(MembershipPlan.sort_order, MembershipPlan.id).first()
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
         pos_session_id=None, booking_id=None, commit=True):
    """Write one ledger row and move the balance with it."""
    credit_change = float(credit_change or 0)
    new_balance = round(float(member.balance or 0) + credit_change, 2)
    if new_balance < -0.005:
        raise CardError(f'Not enough credit. Balance: {int(member.balance or 0):,} IQD.')
    member.balance = new_balance
    tx = CardTransaction(member_id=member.id, kind=kind, credit_change=credit_change, balance_after=new_balance,
                         money_in=float(money_in or 0), method=method if money_in else None, note=(note or '')[:300] or None,
                         user_id=user_id, pos_session_id=pos_session_id, booking_id=booking_id)
    db.session.add(tx)
    if commit:
        db.session.commit()
    return tx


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
    db.session.commit()
    return amount + bonus, bonus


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
    if member.status == 'frozen':
        member.status = 'active'
    post(member, 'renewal', credit_change=plan.included_credit or 0, money_in=plan.price or 0, method=method,
         note=f'Renewed: {plan.name}' + (f' until {member.expires_on:%d %b %Y}' if member.expires_on else ''),
         user_id=user_id)


def spend(member, amount, note, pin=None, check_pin_now=True, pos_session_id=None, booking_id=None, user_id=None,
          commit=True):
    amount = float(amount or 0)
    if amount <= 0:
        return None
    _require_usable(member)
    if check_pin_now:
        check_pin(member, pin)
    if amount > float(member.balance or 0) + 0.005:
        raise CardError(f'Not enough credit: {int(member.balance or 0):,} IQD on the card, {int(amount):,} IQD needed.')
    return post(member, 'spend', credit_change=-amount, note=note, pos_session_id=pos_session_id,
                booking_id=booking_id, user_id=user_id, commit=commit)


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
            'expires_on': member.expires_on.strftime('%d %b %Y') if member.expires_on else None}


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
