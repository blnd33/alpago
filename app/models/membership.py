"""Membership cards: card types, members, the credit ledger, loyalty rewards and offers.

How the pieces fit
- MembershipPlan  a card type the owner defines (price, validity, perks, design).
                  One default type is enough; add more only if wanted.
- Member          one person, one card. Found by card code, link token or phone.
- CardTransaction the ledger. The balance is never typed in: every top-up, spend,
                  refund, reward or correction is a row, and Member.balance is the
                  running total kept in step with it.
- LoyaltyReward   a free court hour (or lounge credit) earned with stamps.
- MemberOffer     discounts and top-up bonuses the owner switches on for members.
"""
import secrets
from datetime import datetime, date, timedelta

from werkzeug.security import generate_password_hash, check_password_hash

from app import db

_CARD_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # no 0/O/1/I

CARD_STYLES = ('silver', 'gold', 'platinum', 'ivory', 'espresso', 'kummel', 'olive', 'clay', 'night')


def _new_card_number():
    while True:
        code = 'ALP-M-' + ''.join(secrets.choice(_CARD_ALPHABET) for _ in range(6))
        if not Member.query.filter_by(card_number=code).first():
            return code


def _new_token():
    return secrets.token_urlsafe(24)


class MembershipPlan(db.Model):
    __tablename__ = 'membership_plan'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(300))
    price = db.Column(db.Integer, nullable=False, default=0)            # what the guest pays for the card
    validity_days = db.Column(db.Integer)                                # NULL = never expires
    included_credit = db.Column(db.Integer, nullable=False, default=0)  # credit loaded when the card is sold
    court_discount = db.Column(db.Integer, nullable=False, default=0)   # % off court time
    lounge_discount = db.Column(db.Integer, nullable=False, default=0)  # % off lounge / shop items
    style = db.Column(db.String(20), nullable=False, default='espresso')
    # Rank ladder: a member moves up to this card type automatically once their top-ups add up to
    # this many IQD (0 = the starting card). Set per card type in Admin > Card types.
    min_deposit = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    # Rank perks. perks: extra benefits shown to members, one per line (staff honour these).
    # book_ahead_days: how far ahead the card can book online (0 = same as the website, 14 days).
    # monthly_free_hours / monthly_credit: given automatically once each calendar month.
    perks = db.Column(db.Text)
    book_ahead_days = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    monthly_free_hours = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    monthly_credit = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    members = db.relationship('Member', backref='plan', lazy='dynamic')

    @property
    def validity_label(self):
        if not self.validity_days:
            return 'No expiry'
        if self.validity_days % 365 == 0:
            n = self.validity_days // 365
            return f'{n} year' + ('s' if n > 1 else '')
        if self.validity_days % 30 == 0:
            n = self.validity_days // 30
            return f'{n} month' + ('s' if n > 1 else '')
        return f'{self.validity_days} days'


class Member(db.Model):
    __tablename__ = 'member'

    id = db.Column(db.Integer, primary_key=True)
    card_number = db.Column(db.String(16), unique=True, nullable=False, index=True)
    token = db.Column(db.String(48), unique=True, nullable=False, index=True)   # private card link
    plan_id = db.Column(db.Integer, db.ForeignKey('membership_plan.id'), nullable=True)

    name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=False, index=True)
    email = db.Column(db.String(120))
    birthday = db.Column(db.Date)
    notes = db.Column(db.Text)

    status = db.Column(db.String(20), nullable=False, default='active')   # active | frozen
    joined_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_on = db.Column(db.Date)

    balance = db.Column(db.Float, nullable=False, default=0)
    court_stamps = db.Column(db.Integer, nullable=False, default=0)
    lounge_stamps = db.Column(db.Integer, nullable=False, default=0)

    pin_hash = db.Column(db.String(255))
    nfc_uid = db.Column(db.String(64), unique=True, index=True)   # NFC tag / card linked to this card
    perk_month = db.Column(db.String(7))          # 'YYYY-MM' of the last monthly perks given
    last_contacted_at = db.Column(db.DateTime)    # last "we miss you" message from the Inactive list
    reminder_stage = db.Column(db.Integer, nullable=False, default=0, server_default='0')   # expiry reminders sent: 0, 1 (first), 2 (last)
    reminded_at = db.Column(db.DateTime)          # staff last messaged the member that the card expires soon
    pin_reset_hash = db.Column(db.String(64))     # sha256 of a one-time PIN reset link sent to the member's phone
    pin_reset_until = db.Column(db.DateTime)      # that link works until then (local time)
    design_seed = db.Column(db.Integer, nullable=False, default=lambda: secrets.randbelow(2 ** 31))
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    transactions = db.relationship('CardTransaction', backref='member', lazy='dynamic',
                                   cascade='all, delete-orphan', order_by='CardTransaction.id.desc()')
    rewards = db.relationship('LoyaltyReward', backref='member', lazy='dynamic', cascade='all, delete-orphan')

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.card_number:
            self.card_number = _new_card_number()
        if not self.token:
            self.token = _new_token()
        if self.design_seed is None:
            self.design_seed = secrets.randbelow(2 ** 31)

    # ---------- state ----------
    @property
    def is_expired(self):
        return bool(self.expires_on and self.expires_on < date.today())

    def days_left(self, today=None):
        return (self.expires_on - (today or date.today())).days if self.expires_on else None

    @property
    def display_status(self):
        if self.status == 'frozen':
            return 'frozen'
        return 'expired' if self.is_expired else 'active'

    @property
    def can_use(self):
        return self.display_status == 'active'

    @property
    def style(self):
        return self.plan.style if self.plan else 'espresso'

    @property
    def first_name(self):
        return (self.name or '').split()[0] if self.name else ''

    def rotate_token(self):
        self.token = _new_token()

    # ---------- PIN ----------
    @property
    def has_pin(self):
        return bool(self.pin_hash)

    def set_pin(self, pin):
        self.pin_hash = generate_password_hash(pin) if pin else None

    def check_pin(self, pin):
        return bool(self.pin_hash) and check_password_hash(self.pin_hash, str(pin or ''))

    # ---------- rewards ----------
    def available_rewards(self, kind=None):
        q = self.rewards.filter_by(status='available')
        if kind:
            q = q.filter_by(kind=kind)
        return q.order_by(LoyaltyReward.id).all()

    def to_public(self):
        return {'name': self.name, 'card_number': self.card_number, 'balance': self.balance,
                'status': self.display_status, 'plan': self.plan.name if self.plan else None}


class CardTransaction(db.Model):
    __tablename__ = 'card_transaction'

    KINDS = ('purchase', 'topup', 'bonus', 'spend', 'refund', 'adjust', 'reward', 'renewal', 'rank', 'perk', 'payout', 'gift', 'replaced')   # payout: credit paid back in cash   # rank: moved up a tier, no money   # gift: a paid gift card put on the card   # replaced: new number for a lost card (money_in = fee)

    id = db.Column(db.Integer, primary_key=True)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)
    credit_change = db.Column(db.Float, nullable=False, default=0)   # + adds to the wallet, - takes from it
    balance_after = db.Column(db.Float, nullable=False, default=0)
    money_in = db.Column(db.Float, nullable=False, default=0)        # cash/card actually received (card sale, top-up)
    method = db.Column(db.String(20))                                # cash | card (money_in)
    pos_session_id = db.Column(db.Integer, db.ForeignKey('pos_session.id', ondelete='SET NULL'), nullable=True)
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True)
    order_id = db.Column(db.Integer, index=True)        # online store order paid (or refunded) with credit
    refund_of_id = db.Column(db.Integer, index=True)    # a refund row: the charge it gives back
    note = db.Column(db.String(300))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)   # local time, like POS payments (reports group by local day)

    user = db.relationship('User')


class LoyaltyReward(db.Model):
    __tablename__ = 'loyalty_reward'

    id = db.Column(db.Integer, primary_key=True)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)        # court_hour
    status = db.Column(db.String(20), nullable=False, default='available')  # available | used | revoked
    earned_at = db.Column(db.DateTime, default=datetime.utcnow)
    used_at = db.Column(db.DateTime)
    pos_session_id = db.Column(db.Integer, db.ForeignKey('pos_session.id', ondelete='SET NULL'), nullable=True)
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True)
    note = db.Column(db.String(200))


class MemberOffer(db.Model):
    __tablename__ = 'member_offer'

    KINDS = ('court_discount', 'lounge_discount', 'topup_bonus', 'announcement')

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.String(500))
    kind = db.Column(db.String(30), nullable=False, default='court_discount')
    value = db.Column(db.Integer, nullable=False, default=0)   # % for discounts and bonus
    plan_id = db.Column(db.Integer, db.ForeignKey('membership_plan.id', ondelete='SET NULL'), nullable=True)  # NULL = every card
    starts_on = db.Column(db.Date)
    ends_on = db.Column(db.Date)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    plan = db.relationship('MembershipPlan')

    @property
    def is_running(self):
        today = date.today()
        return bool(self.is_active and (not self.starts_on or self.starts_on <= today)
                    and (not self.ends_on or self.ends_on >= today))

    def applies_to(self, member):
        return self.is_running and (self.plan_id is None or (member and member.plan_id == self.plan_id))

    @property
    def headline(self):
        if self.kind == 'court_discount':
            return f'{self.value}% off court time'
        if self.kind == 'lounge_discount':
            return f'{self.value}% off the lounge'
        if self.kind == 'topup_bonus':
            return f'+{self.value}% bonus credit on top-ups'
        return self.title


class CardRequest(db.Model):
    """A visitor asks for a membership card on the website; staff accept it (which creates the card) or decline it."""
    __tablename__ = 'card_request'
    STATUSES = ('pending', 'accepted', 'declined')

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=False, index=True)
    email = db.Column(db.String(120))
    note = db.Column(db.String(500))
    lang = db.Column(db.String(5))
    status = db.Column(db.String(20), nullable=False, default='pending', server_default='pending', index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='SET NULL'))
    handled_by = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'))
    handled_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)   # local time, like card activity

    member = db.relationship('Member')
