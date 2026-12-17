"""Find me a game: a player without partners opens a game for a time and level,
others join from the website, and once four have joined the court is booked.

OpenGame        one game (day, start hour, level). status:
                open      waiting for players
                booked    four players joined and a court was booked (booking_id)
                no_court  four joined but every court was taken by then (the venue calls them)
                expired   the start time passed before four joined
                cancelled the host cancelled it
OpenGamePlayer  a player in the game. Phones are never shown on the website; each player
                gets a private status link (token).
"""
import secrets
from datetime import datetime

from app import db

LEVELS = (1, 2, 3)          # 1 beginner, 2 intermediate, 3 advanced
PLAYERS_NEEDED = 4


def _token():
    return secrets.token_urlsafe(12)


class OpenGame(db.Model):
    __tablename__ = 'open_game'

    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(32), unique=True, nullable=False, index=True, default=_token)
    day = db.Column(db.Date, nullable=False, index=True)        # venue day the game starts on
    hour = db.Column(db.Integer, nullable=False)                 # start hour, 0-23
    hours = db.Column(db.Integer, nullable=False, default=1, server_default='1')   # 1 or 2
    level = db.Column(db.Integer, nullable=False, default=2)
    status = db.Column(db.String(12), nullable=False, default='open', index=True)
    booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now)

    players = db.relationship('OpenGamePlayer', backref='game', lazy=True, order_by='OpenGamePlayer.id',
                              cascade='all, delete-orphan')

    @property
    def spots_left(self):
        return max(0, PLAYERS_NEEDED - len(self.players))


class OpenGamePlayer(db.Model):
    __tablename__ = 'open_game_player'

    id = db.Column(db.Integer, primary_key=True)
    game_id = db.Column(db.Integer, db.ForeignKey('open_game.id', ondelete='CASCADE'), nullable=False, index=True)
    token = db.Column(db.String(32), unique=True, nullable=False, index=True, default=_token)
    name = db.Column(db.String(100), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    is_host = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    @property
    def short_name(self):
        """First name and last initial: what other visitors see."""
        parts = (self.name or '').split()
        if not parts:
            return '?'
        return parts[0] + (f' {parts[-1][0]}.' if len(parts) > 1 else '')
