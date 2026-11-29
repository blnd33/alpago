from app import db
from datetime import datetime


class GamingBooking(db.Model):
    __tablename__ = 'gaming_booking'

    id = db.Column(db.Integer, primary_key=True)

    gaming_station_id = db.Column(db.Integer, db.ForeignKey('gaming_station.id'), nullable=False)
    gaming_station = db.relationship('GamingStation', backref='bookings')

    customer_name = db.Column(db.String(100), nullable=False)
    customer_phone = db.Column(db.String(30), nullable=False)

    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    duration_hours = db.Column(db.Integer, default=1)

    original_price = db.Column(db.Float, default=0)
    final_price = db.Column(db.Float, default=0)

    status = db.Column(db.String(20), default='pending')  # pending / confirmed / completed / cancelled
    notes = db.Column(db.Text)
    source = db.Column(db.String(20), default='website')

    created_at = db.Column(db.DateTime, default=datetime.now)

    def get_status_badge(self):
        mapping = {
            'pending': 'badge-pending',
            'confirmed': 'badge-confirmed',
            'completed': 'badge-completed',
            'cancelled': 'badge-cancelled',
        }
        return mapping.get(self.status, 'bg-secondary')
