"""Gift cards bought on the website.

The site takes no online payment, so a gift starts 'unpaid': the buyer pays at the club (or
arranges it on WhatsApp) and staff mark it paid in Admin > Gift cards. Only then is it 'active'
and its gift page shows the code.

GiftCard   status: unpaid | active | used (nothing left) | cancelled
           token   the gift page link (/gift/<token>), sent to the person who gets the gift
           code    what is handed over at the counter; never part of the link
           amount  value in IQD; balance is what is left
GiftUse    every time value is taken from a gift (at the counter, onto a member card, or as a
           payment on a POS bill) or given back (amount < 0). The money is counted once, when
           the gift is paid.
"""
import secrets
from datetime import datetime

from app import db

STYLES = ('terracotta', 'ivory', 'espresso')
_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'      # no 0/O or 1/I


def new_code():
    raw = ''.join(secrets.choice(_ALPHABET) for _ in range(8))
    return f'GIFT-{raw[:4]}-{raw[4:]}'


def clean_code(text):
    raw = ''.join(ch for ch in (text or '').upper() if ch.isalnum())
    if raw.startswith('GIFT'):
        raw = raw[4:]
    return f'GIFT-{raw[:4]}-{raw[4:8]}' if len(raw) == 8 else None


class GiftCard(db.Model):
    __tablename__ = 'gift_card'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(32), unique=True, nullable=False, index=True, default=lambda: secrets.token_urlsafe(16))
    code = db.Column(db.String(20), unique=True, nullable=False, index=True, default=new_code)
    amount = db.Column(db.Float, nullable=False)
    balance = db.Column(db.Float, nullable=False, default=0)
    style = db.Column(db.String(20), nullable=False, default='terracotta')
    to_name = db.Column(db.String(80), nullable=False)
    from_name = db.Column(db.String(80), nullable=False)
    message = db.Column(db.String(300))
    buyer_phone = db.Column(db.String(30), nullable=False)
    status = db.Column(db.String(12), nullable=False, default='unpaid', index=True)
    paid_method = db.Column(db.String(20))                 # cash | card
    paid_at = db.Column(db.DateTime)
    paid_by_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'), nullable=True)
    expires_on = db.Column(db.Date)
    cancelled_at = db.Column(db.DateTime)                  # a paid gift cancelled then: its money went back to the buyer
    # Expiry reminders: 0 none yet, 1 the "a month left" one went out, 2 the "a week left" one
    reminder_stage = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    reminded_at = db.Column(db.DateTime)                   # staff last messaged the buyer about it
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)

    uses = db.relationship('GiftUse', backref='gift', lazy=True, order_by='GiftUse.id', cascade='all, delete-orphan')

    @property
    def number(self):
        return f'G{self.id:04d}'

    def is_expired(self, today=None):
        return bool(self.expires_on and (today or datetime.now().date()) > self.expires_on)

    def usable(self, today=None):
        return self.status == 'active' and self.balance > 0 and not self.is_expired(today)

    def days_left(self, today=None):
        """Days until the last day it can be used (0 on that day), or None without an expiry."""
        if not self.expires_on:
            return None
        return (self.expires_on - (today or datetime.now().date())).days


class GiftUse(db.Model):
    __tablename__ = 'gift_use'

    id = db.Column(db.Integer, primary_key=True)
    gift_id = db.Column(db.Integer, db.ForeignKey('gift_card.id', ondelete='CASCADE'), nullable=False, index=True)
    amount = db.Column(db.Float, nullable=False)           # + taken from the gift, - given back
    kind = db.Column(db.String(12), nullable=False, default='counter')   # counter | card | undo | pos | pos_back | refund
    # pos: paid part of a POS bill with the gift; pos_back: a return on that bill put value back (amount < 0)
    # refund: the gift was cancelled and what was left went back to the buyer as money
    # extend: a manager moved the use-by date (amount 0)
    # online: paid a booking or order on the website; online_back: it was cancelled, value back on the gift (amount < 0)
    pos_session_id = db.Column(db.Integer, db.ForeignKey('pos_session.id', ondelete='SET NULL'), nullable=True, index=True)
    # online: paid a website court booking (booking_id) or a store / lounge pre-order (order_id)
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True, index=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id', ondelete='SET NULL'), nullable=True, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='SET NULL'), nullable=True)
    method = db.Column(db.String(20))                      # refund only: cash | card, how the buyer got the money
    note = db.Column(db.String(200))
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    user = db.relationship('User')
    pos_session = db.relationship('POSSession')
