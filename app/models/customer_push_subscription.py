from app import db
from datetime import datetime


class CustomerPushSubscription(db.Model):
    __tablename__ = 'customer_push_subscription'

    id = db.Column(db.Integer, primary_key=True)
    endpoint = db.Column(db.Text, unique=True, nullable=False)
    p256dh = db.Column(db.Text, nullable=False)
    auth = db.Column(db.String(64), nullable=False)

    # one of these two will be set
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id'), nullable=True)
    gaming_booking_id = db.Column(db.Integer, db.ForeignKey('gaming_booking.id'), nullable=True)
    waitlist_entry_id = db.Column(db.Integer, db.ForeignKey('waitlist_entry.id', ondelete='SET NULL'), nullable=True)
    # a gift card: remind whoever holds it before it expires
    gift_card_id = db.Column(db.Integer, db.ForeignKey('gift_card.id', ondelete='SET NULL'), nullable=True, index=True)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='SET NULL'), nullable=True, index=True)   # membership card expiry reminders
    coach_lesson_id = db.Column(db.Integer, db.ForeignKey('coach_lesson.id', ondelete='SET NULL'), nullable=True, index=True)  # session reminders
    lang = db.Column(db.String(5))                        # site language when they signed up (for the message)

    reminder_1h_sent = db.Column(db.Boolean, default=False, nullable=False)
    reminder_15m_sent = db.Column(db.Boolean, default=False, nullable=False)

    customer_name = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    booking = db.relationship('Booking', backref='push_subscriptions', foreign_keys=[booking_id])
    gaming_booking = db.relationship('GamingBooking', backref='push_subscriptions', foreign_keys=[gaming_booking_id])
    waitlist_entry = db.relationship('WaitlistEntry', backref='push_subscriptions', foreign_keys=[waitlist_entry_id])
    gift_card = db.relationship('GiftCard', backref='push_subscriptions', foreign_keys=[gift_card_id])
    coach_lesson = db.relationship('CoachLesson', backref=db.backref('push_subscriptions', lazy=True), foreign_keys=[coach_lesson_id])
    member = db.relationship('Member', backref=db.backref('push_subscriptions', lazy=True), foreign_keys=[member_id])
