"""Recurring bookings: one weekly series that owns many ordinary Booking rows."""
from datetime import datetime, date

from app import db
from app.utils.formatting import format_hour

WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


class BookingSeries(db.Model):
    __tablename__ = 'booking_series'

    id = db.Column(db.Integer, primary_key=True)
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=False)
    customer_name = db.Column(db.String(100), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=False)

    # Venue-day based: weekday of the venue day, the first and last venue day of the series.
    weekday = db.Column(db.Integer, nullable=False)  # 0 = Monday
    start_hour = db.Column(db.Integer, nullable=False)
    duration_hours = db.Column(db.Integer, nullable=False, default=1)
    first_day = db.Column(db.Date, nullable=False)
    weeks = db.Column(db.Integer, nullable=False, default=1)
    price_per_session = db.Column(db.Float, nullable=False, default=0)

    status = db.Column(db.String(20), nullable=False, default='active')  # active | cancelled
    notes = db.Column(db.Text)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    stadium = db.relationship('Stadium')
    bookings = db.relationship('Booking', backref='series', lazy='dynamic',
                               foreign_keys='Booking.series_id', order_by='Booking.date')

    @property
    def weekday_name(self):
        return WEEKDAYS[self.weekday % 7]

    @property
    def time_label(self):
        end = (self.start_hour + (self.duration_hours or 1)) % 24
        return f'{format_hour(self.start_hour)}–{format_hour(end)}'

    @property
    def summary(self):
        court = self.stadium.name if self.stadium else 'Court'
        return f'Every {self.weekday_name} {self.time_label} · {court}'

    def active_bookings(self):
        return [b for b in self.bookings if b.status in ('pending', 'confirmed', 'pending_cancel')]

    def upcoming_bookings(self):
        today = date.today()
        return [b for b in self.active_bookings() if b.display_date >= today]

    def next_booking(self):
        upcoming = self.upcoming_bookings()
        return upcoming[0] if upcoming else None
