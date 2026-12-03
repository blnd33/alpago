"""Court closures: maintenance, private events or tournaments.

A block closes one court (or every court when stadium_id is NULL) between two
datetimes. Blocked hours are unavailable in the booking API, recurring bookings
skip them, and the admin timeline shows them in grey.
"""
from datetime import datetime, timedelta

from app import db


class CourtBlock(db.Model):
    __tablename__ = 'court_block'

    id = db.Column(db.Integer, primary_key=True)
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=True, index=True)  # NULL = all courts
    start_at = db.Column(db.DateTime, nullable=False, index=True)
    end_at = db.Column(db.DateTime, nullable=False, index=True)
    reason = db.Column(db.String(200))
    kind = db.Column(db.String(20), nullable=False, default='maintenance')  # maintenance | event | tournament | lesson
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournament.id', ondelete='CASCADE'), nullable=True)
    lesson_id = db.Column(db.Integer, db.ForeignKey('coach_lesson.id', ondelete='CASCADE'), nullable=True, index=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    stadium = db.relationship('Stadium')

    @property
    def court_name(self):
        return self.stadium.name if self.stadium else None

    @property
    def is_current(self):
        now = datetime.now()
        return self.start_at <= now < self.end_at

    @property
    def is_past(self):
        return self.end_at <= datetime.now()

    def covers(self, stadium_id, slot_start: datetime, hours: int = 1) -> bool:
        """True when this block overlaps [slot_start, slot_start + hours) on the court."""
        if self.stadium_id is not None and stadium_id is not None and int(self.stadium_id) != int(stadium_id):
            return False
        slot_end = slot_start + timedelta(hours=max(1, int(hours or 1)))
        return self.start_at < slot_end and slot_start < self.end_at


def blocks_between(start: datetime, end: datetime, stadium_id=None):
    """Blocks overlapping [start, end) for a court (court-specific and venue-wide)."""
    q = CourtBlock.query.filter(CourtBlock.start_at < end, CourtBlock.end_at > start)
    if stadium_id is not None:
        q = q.filter(db.or_(CourtBlock.stadium_id.is_(None), CourtBlock.stadium_id == int(stadium_id)))
    return q.order_by(CourtBlock.start_at).all()


def find_block(stadium_id, slot_start: datetime, hours: int = 1):
    """First block that closes the court for any part of the requested slot, else None."""
    slot_end = slot_start + timedelta(hours=max(1, int(hours or 1)))
    for block in blocks_between(slot_start, slot_end, stadium_id):
        if block.covers(stadium_id, slot_start, hours):
            return block
    return None
