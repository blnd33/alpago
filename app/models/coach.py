import json
import secrets
from datetime import datetime
from app import db


class Coach(db.Model):
    __tablename__ = 'coach'

    STATUS_AVAILABLE = 'available'
    STATUS_COMING_SOON = 'coming_soon'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    image = db.Column(db.String(255), nullable=True)
    bio = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default=STATUS_AVAILABLE)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Private lessons booked online
    phone = db.Column(db.String(20))
    lesson_price = db.Column(db.Integer, nullable=False, default=0, server_default='0')   # IQD per hour, court included
    weekly_hours = db.Column(db.Text)            # JSON {"0": [16, 17], ...}: weekday (Mon=0) -> start hours
    takes_lessons = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    schedule_token = db.Column(db.String(48), unique=True, index=True)   # coach's private schedule link

    training_requests = db.relationship(
        'CoachTrainingRequest',
        backref='coach',
        lazy=True,
        cascade='all, delete-orphan'
    )

    lessons = db.relationship('CoachLesson', backref='coach', lazy='dynamic', cascade='all, delete-orphan')

    def __repr__(self):
        return f'<Coach {self.id} - {self.name}>'

    # ---------- lessons ----------
    def hours_for(self, weekday):
        """Start hours the coach teaches on a weekday (0 = Monday)."""
        try:
            data = json.loads(self.weekly_hours or '{}')
        except ValueError:
            data = {}
        return sorted({int(h) % 24 for h in data.get(str(int(weekday)), [])})

    def set_weekly_hours(self, mapping):
        clean = {str(d): sorted({int(h) % 24 for h in hours}) for d, hours in mapping.items() if hours}
        self.weekly_hours = json.dumps(clean, sort_keys=True)

    @property
    def has_hours(self):
        return any(self.hours_for(d) for d in range(7))

    @property
    def bookable(self):
        """Shown on the public lessons page."""
        return bool(self.is_active and self.takes_lessons and self.is_available() and self.has_hours)

    def ensure_token(self):
        if not self.schedule_token:
            self.schedule_token = secrets.token_urlsafe(24)
        return self.schedule_token

    def rotate_token(self):
        self.schedule_token = secrets.token_urlsafe(24)

    def is_available(self):
        return self.status == self.STATUS_AVAILABLE

    def is_coming_soon(self):
        return self.status == self.STATUS_COMING_SOON

    def get_status_text(self, lang='ar'):
        texts = {
            self.STATUS_AVAILABLE: {
                'ar': 'متاح',
                'ku': 'بەردەستە',
                'en': 'Available'
            },
            self.STATUS_COMING_SOON: {
                'ar': 'قريباً',
                'ku': 'ب زوویی',
                'en': 'Coming Soon'
            }
        }
        return texts.get(self.status, {}).get(lang, self.status)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'image': self.image,
            'bio': self.bio,
            'status': self.status,
            'status_text_ar': self.get_status_text('ar'),
            'status_text_ku': self.get_status_text('ku'),
            'status_text_en': self.get_status_text('en'),
            'is_active': self.is_active,
            'created_at': str(self.created_at) if self.created_at else None
        }