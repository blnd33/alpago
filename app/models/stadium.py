# app/models/stadium.py
from app import db
from datetime import datetime


class Stadium(db.Model):
    __tablename__ = 'stadium'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    description = db.Column(db.Text)
    location = db.Column(db.String(200))
    price_per_hour = db.Column(db.Float, default=80000)
    is_active = db.Column(db.Boolean, default=True)
    image_url = db.Column(db.String(200))
    show_in_pos = db.Column(db.Boolean, default=True)
    show_in_booking = db.Column(db.Boolean, default=True)

    # Alpago court presentation (public site)
    court_type = db.Column(db.String(30), default='indoor')   # indoor | outdoor | panoramic
    features = db.Column(db.Text)                              # one feature per line
    sort_order = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    bookings = db.relationship('Booking', backref='stadium', lazy=True, cascade='all, delete-orphan')

    def __repr__(self):
        return f'<Stadium {self.name}>'

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'location': self.location,
            'price_per_hour': self.price_per_hour,
            'is_active': self.is_active,
            'image_url': self.image_url,
            'court_type': self.court_type,
            'features': self.feature_list,
            'sort_order': self.sort_order,
        }

    @property
    def feature_list(self):
        return [f.strip() for f in (self.features or '').splitlines() if f.strip()]


# UI name for this concept is "Court"; the table stays `stadium`.
Court = Stadium
