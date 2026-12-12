"""Tournaments and Americano nights.

Formats
- americano:   individual sign-ups; partners rotate every round; each match is played
               to a fixed number of points and every player keeps the points their
               side scored. Ranking = total points.
- round_robin: fixed pairs; every pair plays every other pair once.
               Ranking = wins, then game difference, then games won.
- knockout:    fixed pairs; single-elimination bracket with byes for the top seeds.
"""
from datetime import datetime

from app import db
from app.utils.formatting import format_hour

FORMATS = ('americano', 'round_robin', 'knockout')
STATUSES = ('draft', 'open', 'closed', 'live', 'finished')


class Tournament(db.Model):
    __tablename__ = 'tournament'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    format = db.Column(db.String(20), nullable=False, default='americano')
    description = db.Column(db.Text)

    day = db.Column(db.Date, nullable=False)
    start_hour = db.Column(db.Integer, nullable=False, default=19)
    end_hour = db.Column(db.Integer, nullable=False, default=23)
    court_ids = db.Column(db.String(200))  # comma separated stadium ids
    block_courts = db.Column(db.Boolean, nullable=False, default=True)

    points_per_match = db.Column(db.Integer, nullable=False, default=24)  # americano
    max_entries = db.Column(db.Integer, nullable=False, default=16)
    entry_fee = db.Column(db.Integer, nullable=False, default=0)
    level = db.Column(db.String(60))

    status = db.Column(db.String(20), nullable=False, default='draft')
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    entries = db.relationship('TournamentEntry', backref='tournament', lazy=True, cascade='all, delete-orphan',
                              order_by='TournamentEntry.id')
    matches = db.relationship('TournamentMatch', backref='tournament', lazy=True, cascade='all, delete-orphan',
                              order_by=lambda: (TournamentMatch.round_no, TournamentMatch.position))
    blocks = db.relationship('CourtBlock', backref='tournament', lazy=True, cascade='all, delete-orphan')

    # ---------- helpers ----------
    @property
    def is_team_format(self):
        return self.format in ('round_robin', 'knockout')

    @property
    def court_id_list(self):
        out = []
        for part in (self.court_ids or '').split(','):
            part = part.strip()
            if part.isdigit():
                out.append(int(part))
        return out

    def courts(self):
        from app.models.stadium import Stadium
        ids = self.court_id_list
        if not ids:
            return []
        rows = Stadium.query.filter(Stadium.id.in_(ids)).all()
        order = {cid: i for i, cid in enumerate(ids)}
        return sorted(rows, key=lambda s: order.get(s.id, 99))

    @property
    def active_entries(self):
        return [e for e in self.entries if e.status != 'withdrawn']

    @property
    def spots_left(self):
        return max(0, int(self.max_entries or 0) - len(self.active_entries))

    @property
    def registration_open(self):
        return self.status == 'open' and self.spots_left > 0

    @property
    def is_public(self):
        return self.status != 'draft'

    @property
    def has_draw(self):
        return bool(self.matches)

    @property
    def has_results(self):
        return any(m.status == 'played' for m in self.matches)

    @property
    def time_label(self):
        return f'{format_hour(self.start_hour)}–{format_hour(self.end_hour)}'

    @property
    def entry_noun(self):
        return 'team' if self.is_team_format else 'player'

    def rounds(self):
        """[(round_no, [matches])] in order."""
        grouped = {}
        for m in self.matches:
            grouped.setdefault(m.round_no, []).append(m)
        return [(r, sorted(ms, key=lambda m: m.position)) for r, ms in sorted(grouped.items())]

    def entry_map(self):
        return {e.id: e for e in self.entries}

    def champion(self):
        if self.format == 'knockout':
            finals = [m for m in self.matches if m.next_match_id is None and m.status == 'played']
            if finals:
                return finals[-1].winner_entries()
            return None
        table = self.standings()
        if table and all(m.status in ('played', 'bye') for m in self.matches) and self.matches:
            return [table[0]['entry']]
        return None

    def standings(self):
        """Ranking table for americano and round robin (knockout returns [])."""
        if self.format == 'knockout':
            return []
        rows = {e.id: {'entry': e, 'played': 0, 'won': 0, 'drawn': 0, 'lost': 0, 'for': 0, 'against': 0}
                for e in self.active_entries}
        for m in self.matches:
            if m.status != 'played' or m.score_a is None or m.score_b is None:
                continue
            for side, own, other in (('a', m.score_a, m.score_b), ('b', m.score_b, m.score_a)):
                for eid in m.side_ids(side):
                    r = rows.get(eid)
                    if not r:
                        continue
                    r['played'] += 1
                    r['for'] += own
                    r['against'] += other
                    if own > other:
                        r['won'] += 1
                    elif own < other:
                        r['lost'] += 1
                    else:
                        r['drawn'] += 1
        table = list(rows.values())
        for r in table:
            r['diff'] = r['for'] - r['against']
        if self.format == 'americano':
            table.sort(key=lambda r: (-r['for'], -r['diff'], -r['won'], r['entry'].display_name.lower()))
        else:
            table.sort(key=lambda r: (-r['won'], -r['diff'], -r['for'], r['entry'].display_name.lower()))
        for i, r in enumerate(table, 1):
            r['rank'] = i
        return table


class TournamentEntry(db.Model):
    __tablename__ = 'tournament_entry'

    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournament.id', ondelete='CASCADE'), nullable=False, index=True)
    player1 = db.Column(db.String(100), nullable=False)
    player2 = db.Column(db.String(100))  # team formats
    team_name = db.Column(db.String(100))
    phone = db.Column(db.String(20))
    level = db.Column(db.String(60))
    seed = db.Column(db.Integer)
    paid = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(20), nullable=False, default='registered')  # registered | withdrawn
    source = db.Column(db.String(20), nullable=False, default='website')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def display_name(self):
        if self.team_name:
            return self.team_name
        if self.player2:
            return f'{self.player1} & {self.player2}'
        return self.player1

    @property
    def short_name(self):
        if self.team_name:
            return self.team_name
        if self.player2:
            return f'{self.player1.split()[0]} / {self.player2.split()[0]}'
        return self.player1


class TournamentMatch(db.Model):
    __tablename__ = 'tournament_match'

    id = db.Column(db.Integer, primary_key=True)
    tournament_id = db.Column(db.Integer, db.ForeignKey('tournament.id', ondelete='CASCADE'), nullable=False, index=True)
    round_no = db.Column(db.Integer, nullable=False, default=1)
    position = db.Column(db.Integer, nullable=False, default=0)
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=True)

    # Side A / side B. Team formats use only a1 and b1 (the team entry).
    a1_id = db.Column(db.Integer, db.ForeignKey('tournament_entry.id', ondelete='SET NULL'), nullable=True)
    a2_id = db.Column(db.Integer, db.ForeignKey('tournament_entry.id', ondelete='SET NULL'), nullable=True)
    b1_id = db.Column(db.Integer, db.ForeignKey('tournament_entry.id', ondelete='SET NULL'), nullable=True)
    b2_id = db.Column(db.Integer, db.ForeignKey('tournament_entry.id', ondelete='SET NULL'), nullable=True)

    score_a = db.Column(db.Integer)
    score_b = db.Column(db.Integer)
    status = db.Column(db.String(20), nullable=False, default='scheduled')  # scheduled | played | bye

    # Knockout: the winner moves into next_match on side next_side ('a' or 'b').
    next_match_id = db.Column(db.Integer, db.ForeignKey('tournament_match.id', ondelete='SET NULL'), nullable=True)
    next_side = db.Column(db.String(1))

    stadium = db.relationship('Stadium')

    def side_ids(self, side):
        ids = (self.a1_id, self.a2_id) if side == 'a' else (self.b1_id, self.b2_id)
        return [i for i in ids if i]

    def side_entries(self, side, entries=None):
        entries = entries or self.tournament.entry_map()
        return [entries[i] for i in self.side_ids(side) if i in entries]

    def side_label(self, side, entries=None):
        people = self.side_entries(side, entries)
        if not people:
            return None
        return ' & '.join(p.short_name if len(people) > 1 else p.display_name for p in people)

    @property
    def is_ready(self):
        return bool(self.side_ids('a')) and bool(self.side_ids('b'))

    def winner_side(self):
        if self.status == 'bye':
            return 'a' if self.side_ids('a') else 'b'
        if self.status != 'played' or self.score_a is None or self.score_b is None or self.score_a == self.score_b:
            return None
        return 'a' if self.score_a > self.score_b else 'b'

    def winner_entries(self):
        side = self.winner_side()
        return self.side_entries(side) if side else None
