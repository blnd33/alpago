"""Waitlist: a guest asks to be told when a taken slot opens up."""
import secrets
from datetime import datetime, date

from app import db
from app.utils.formatting import format_hour

WAITLIST_STATUSES = ('waiting', 'notified', 'booked', 'cancelled')


class WaitlistEntry(db.Model):
    __tablename__ = 'waitlist_entry'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(32), unique=True, index=True, default=lambda: secrets.token_urlsafe(16))
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=True)  # NULL = any court

    # The venue day the guest picked (after-midnight hours belong to the previous day,
    # exactly like Booking.display_date) and the first hour they want.
    day = db.Column(db.Date, nullable=False, index=True)
    start_hour = db.Column(db.Integer, nullable=False)
    duration_hours = db.Column(db.Integer, nullable=False, default=1)

    customer_name = db.Column(db.String(100), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=False, index=True)
    note = db.Column(db.String(300))

    status = db.Column(db.String(20), nullable=False, default='waiting', index=True)
    source = db.Column(db.String(20), nullable=False, default='website')  # website | admin
    notified_at = db.Column(db.DateTime)
    notified_court_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=True)
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    stadium = db.relationship('Stadium', foreign_keys=[stadium_id])
    notified_court = db.relationship('Stadium', foreign_keys=[notified_court_id])
    booking = db.relationship('Booking', foreign_keys=[booking_id])

    @property
    def court_label(self):
        return self.stadium.name if self.stadium else None

    @property
    def time_label(self):
        end = (self.start_hour + (self.duration_hours or 1)) % 24
        return f'{format_hour(self.start_hour)}–{format_hour(end)}'

    @property
    def is_expired(self):
        return self.day < date.today() and self.status in ('waiting', 'notified')

    @property
    def display_status(self):
        return 'expired' if self.is_expired else self.status

    def to_dict(self):
        return {
            'id': self.id, 'stadium_id': self.stadium_id, 'court': self.court_label,
            'day': self.day.isoformat(), 'start_hour': self.start_hour, 'duration_hours': self.duration_hours,
            'time': self.time_label, 'customer_name': self.customer_name, 'customer_phone': self.customer_phone,
            'status': self.display_status, 'created_at': self.created_at.isoformat() if self.created_at else None,
        }
