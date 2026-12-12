"""Private lessons with a coach, booked online or by staff.

A lesson holds a court for its time with a CourtBlock (kind 'lesson'), so the
booking site, the admin timeline and the POS all see the court as taken. The
block is removed when the lesson is cancelled. The lesson price includes the court.
"""
import secrets
from datetime import datetime, timedelta

from app import db
from app.utils.formatting import format_clock

_CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def _new_code():
    while True:
        code = 'LSN-' + ''.join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        if not CoachLesson.query.filter_by(code=code).first():
            return code


class CoachLesson(db.Model):
    __tablename__ = 'coach_lesson'

    STATUSES = ('pending', 'confirmed', 'completed', 'cancelled', 'no_show')
    ACTIVE = ('pending', 'confirmed')
    LEVELS = ('beginner', 'intermediate', 'advanced')

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(12), unique=True, nullable=False, index=True)
    token = db.Column(db.String(48), unique=True, nullable=False, index=True)   # guest's status link
    coach_id = db.Column(db.Integer, db.ForeignKey('coach.id', ondelete='CASCADE'), nullable=False, index=True)
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id', ondelete='SET NULL'), nullable=True)

    day = db.Column(db.Date, nullable=False, index=True)          # venue day the guest picked
    start_at = db.Column(db.DateTime, nullable=False, index=True)  # real start (after-midnight hours roll over)
    hours = db.Column(db.Integer, nullable=False, default=1)

    player_name = db.Column(db.String(100), nullable=False)
    player_phone = db.Column(db.String(20), nullable=False)
    players = db.Column(db.Integer, nullable=False, default=1)
    level = db.Column(db.String(20))
    note = db.Column(db.String(300))

    price = db.Column(db.Integer, nullable=False, default=0)
    status = db.Column(db.String(20), nullable=False, default='pending', index=True)
    source = db.Column(db.String(20), nullable=False, default='website')   # website | admin
    paid_amount = db.Column(db.Integer, nullable=False, default=0)
    paid_method = db.Column(db.String(20))                                 # cash | card
    paid_at = db.Column(db.DateTime)

    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    confirmed_at = db.Column(db.DateTime)
    cancelled_at = db.Column(db.DateTime)
    cancel_reason = db.Column(db.String(200))

    stadium = db.relationship('Stadium')
    court_block = db.relationship('CourtBlock', backref='lesson', uselist=False, cascade='all, delete-orphan',
                                  foreign_keys='CourtBlock.lesson_id')

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.code:
            self.code = _new_code()
        if not self.token:
            self.token = secrets.token_urlsafe(24)

    @property
    def end_at(self):
        return self.start_at + timedelta(hours=max(1, int(self.hours or 1)))

    @property
    def is_active(self):
        return self.status in self.ACTIVE

    @property
    def is_paid(self):
        return (self.paid_amount or 0) > 0

    @property
    def is_past(self):
        return self.end_at <= datetime.now()

    @property
    def court_name(self):
        return self.stadium.name if self.stadium else None

    @property
    def time_label(self):
        return f'{format_clock(self.start_at)}–{format_clock(self.end_at)}'
