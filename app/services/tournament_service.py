"""Draws, scores and court blocking for tournaments and Americano nights."""
import itertools
import math
import random
from datetime import timedelta

from app import db
from app.models.court_block import CourtBlock
from app.models.settings import Settings
from app.models.tournament import Tournament, TournamentEntry, TournamentMatch
from app.services.slots import slot_start


class DrawError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Time window and court closures
# ---------------------------------------------------------------------------
def event_window(t, settings=None):
    settings = settings or Settings.query.first()
    start = slot_start(t.day, t.start_hour, settings)
    end = slot_start(t.day, t.end_hour, settings)
    if end <= start:
        end += timedelta(days=1)
    return start, end


def sync_blocks(t):
    """Keep the tournament's court closures in line with its courts, time and status."""
    for b in list(t.blocks):
        db.session.delete(b)
    db.session.flush()
    if not t.block_courts or t.status == 'draft' or not t.court_id_list:
        return 0
    start, end = event_window(t)
    for cid in t.court_id_list:
        db.session.add(CourtBlock(stadium_id=cid, start_at=start, end_at=end, kind='tournament',
                                  reason=f'Tournament: {t.name}'[:200], tournament_id=t.id))
    return len(t.court_id_list)


def suggested_rounds(t):
    n = len(t.active_entries)
    if t.format == 'americano':
        courts = max(1, len(t.court_id_list) or 1)
        per_round = min(courts, n // 4) or 1
        start, end = event_window(t)
        minutes = max(60, int((end - start).total_seconds() // 60))
        match_minutes = max(10, int(round((t.points_per_match or 24) * 0.75)))  # ~45 s a point
        by_time = max(1, minutes // match_minutes)
        ideal = n - 1 if n % 4 == 0 else n
        # every player should play roughly the same number of games
        return max(1, min(ideal, by_time, 15))
    if t.format == 'round_robin':
        return n - 1 if n % 2 == 0 else n
    return max(1, math.ceil(math.log2(max(2, n))))


# ---------------------------------------------------------------------------
# Draws
# ---------------------------------------------------------------------------
def _clear(t):
    for m in list(t.matches):
        db.session.delete(m)
    db.session.flush()


def _court_for(t, index):
    ids = t.court_id_list
    return ids[index % len(ids)] if ids else None


def draw_americano(t, rounds, seed=None):
    players = [e.id for e in t.active_entries]
    n = len(players)
    if n < 4:
        raise DrawError('An Americano needs at least 4 players.')
    courts = max(1, len(t.court_id_list) or 1)
    per_round = min(courts, n // 4)
    rng = random.Random(seed)
    partners = {}   # frozenset(pair) -> times played together
    opponents = {}  # frozenset(pair) -> times played against
    sat_out = {p: 0 for p in players}
    played = {p: 0 for p in players}

    def pair_cost(a, b):
        return partners.get(frozenset((a, b)), 0)

    def opp_cost(x, y):
        return sum(opponents.get(frozenset((a, b)), 0) for a in x for b in y)

    def split_cost(group):
        a, b, c, d = group
        best = None
        for (p1, p2), (q1, q2) in (((a, b), (c, d)), ((a, c), (b, d)), ((a, d), (b, c))):
            cost = 10 * (pair_cost(p1, p2) + pair_cost(q1, q2)) + opp_cost((p1, p2), (q1, q2))
            if best is None or cost < best[0]:
                best = (cost, (p1, p2), (q1, q2))
        return best

    matches = []
    for r in range(1, int(rounds) + 1):
        resting = n - per_round * 4
        # Whoever has rested least (and played most) sits this round out, so rests spread evenly.
        rest = set(sorted(players, key=lambda p: (sat_out[p], -played[p], rng.random()))[:resting]) if resting else set()
        active = [p for p in players if p not in rest]
        best_round = None
        for _ in range(250):
            rng.shuffle(active)
            groups = [active[i:i + 4] for i in range(0, per_round * 4, 4)]
            plans = [split_cost(g) for g in groups]
            total = sum(p[0] for p in plans)
            if best_round is None or total < best_round[0]:
                best_round = (total, plans)
            if total == 0:
                break
        for pos, (_, side_a, side_b) in enumerate(best_round[1]):
            matches.append(TournamentMatch(tournament_id=t.id, round_no=r, position=pos, stadium_id=_court_for(t, pos),
                                           a1_id=side_a[0], a2_id=side_a[1], b1_id=side_b[0], b2_id=side_b[1]))
            partners[frozenset(side_a)] = partners.get(frozenset(side_a), 0) + 1
            partners[frozenset(side_b)] = partners.get(frozenset(side_b), 0) + 1
            for a in side_a:
                for b in side_b:
                    opponents[frozenset((a, b))] = opponents.get(frozenset((a, b)), 0) + 1
            for p in side_a + side_b:
                played[p] += 1
        for p in rest:
            sat_out[p] += 1
    return matches


def draw_round_robin(t):
    teams = [e.id for e in t.active_entries]
    if len(teams) < 3:
        raise DrawError('A round robin needs at least 3 teams.')
    rng = random.Random()
    rng.shuffle(teams)
    if len(teams) % 2:
        teams.append(None)  # bye
    n = len(teams)
    matches = []
    for r in range(n - 1):
        pos = 0
        for i in range(n // 2):
            a, b = teams[i], teams[n - 1 - i]
            if a is None or b is None:
                continue
            if r % 2 and i == 0:
                a, b = b, a
            matches.append(TournamentMatch(tournament_id=t.id, round_no=r + 1, position=pos,
                                           stadium_id=_court_for(t, pos), a1_id=a, b1_id=b))
            pos += 1
        teams = [teams[0]] + [teams[-1]] + teams[1:-1]
    return matches


def _seed_positions(size):
    """Bracket slot order for seeds 1..size, e.g. 8 -> [1, 8, 4, 5, 2, 7, 3, 6]."""
    order = [1]
    while len(order) < size:
        m = len(order) * 2
        order = [x for s in order for x in (s, m + 1 - s)]
    return order


def draw_knockout(t):
    entries = list(t.active_entries)
    if len(entries) < 2:
        raise DrawError('A knockout needs at least 2 teams.')
    seeded = sorted([e for e in entries if e.seed], key=lambda e: e.seed)
    rest = [e for e in entries if not e.seed]
    random.shuffle(rest)
    ordered = seeded + rest
    size = 1 << (len(ordered) - 1).bit_length()
    # positions[i] is the seed number that goes in bracket slot i; missing seeds are byes.
    positions = _seed_positions(size)
    slots = [None] * size
    for idx, seed_number in enumerate(positions):
        if seed_number <= len(ordered):
            slots[idx] = ordered[seed_number - 1].id

    rounds = int(math.log2(size))
    all_rounds = []
    for r in range(1, rounds + 1):
        count = size >> r
        all_rounds.append([TournamentMatch(tournament_id=t.id, round_no=r, position=p) for p in range(count)])
    for ms in all_rounds:
        db.session.add_all(ms)
    db.session.flush()
    for r, ms in enumerate(all_rounds[:-1]):
        for p, m in enumerate(ms):
            m.next_match_id = all_rounds[r + 1][p // 2].id
            m.next_side = 'a' if p % 2 == 0 else 'b'
    for p, m in enumerate(all_rounds[0]):
        m.a1_id, m.b1_id = slots[2 * p], slots[2 * p + 1]
        m.stadium_id = _court_for(t, p)
    db.session.flush()
    for m in all_rounds[0]:
        if bool(m.a1_id) != bool(m.b1_id):  # one team and an empty slot: straight through
            m.status = 'bye'
            _advance(m)
    return []  # matches were added above (they need ids to link rounds)


def generate_draw(t, rounds=None):
    if t.has_results:
        raise DrawError('Results are already in. Clear the scores before making a new draw.')
    _clear(t)
    if t.format == 'americano':
        matches = draw_americano(t, rounds or suggested_rounds(t))
    elif t.format == 'round_robin':
        matches = draw_round_robin(t)
    else:
        matches = draw_knockout(t)
    db.session.add_all(matches)
    if t.status == 'open':
        t.status = 'closed'
    db.session.commit()
    return len(t.matches)


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------
def _advance(m):
    """Put the winner of a knockout match into the next match."""
    if not m.next_match_id:
        return
    nxt = db.session.get(TournamentMatch, m.next_match_id)
    winner = m.side_ids(m.winner_side())[0] if m.winner_side() else None
    if m.next_side == 'a':
        nxt.a1_id = winner
    else:
        nxt.b1_id = winner


def record_score(t, match, score_a, score_b):
    if score_a is None or score_b is None:
        # clear
        if t.format == 'knockout' and match.next_match_id:
            nxt = db.session.get(TournamentMatch, match.next_match_id)
            if nxt.status == 'played':
                raise DrawError('The next round has already been played. Clear that score first.')
        match.score_a = match.score_b = None
        match.status = 'scheduled'
        if t.format == 'knockout':
            _advance(match)
        db.session.commit()
        return
    if score_a < 0 or score_b < 0:
        raise DrawError('Scores cannot be negative.')
    if not match.is_ready:
        raise DrawError('Both sides must be known before entering a score.')
    if t.format == 'knockout':
        if score_a == score_b:
            raise DrawError('A knockout match needs a winner.')
        if match.next_match_id:
            nxt = db.session.get(TournamentMatch, match.next_match_id)
            if nxt.status == 'played' and match.score_a is not None and \
                    (match.score_a > match.score_b) != (score_a > score_b):
                raise DrawError('The next round has already been played. Clear that score first.')
    match.score_a, match.score_b = int(score_a), int(score_b)
    match.status = 'played'
    if t.format == 'knockout':
        _advance(match)
    if t.status in ('open', 'closed'):
        t.status = 'live'
    if t.matches and all(m.status in ('played', 'bye') for m in t.matches):
        t.status = 'finished'
    db.session.commit()


def americano_warning(t, score_a, score_b):
    if t.format == 'americano' and t.points_per_match and score_a is not None and score_b is not None \
            and score_a + score_b != t.points_per_match:
        return f'Scores add up to {score_a + score_b}, not {t.points_per_match}. Saved anyway.'
    return None


def bracket(t):
    """Knockout rounds with friendly names."""
    rounds = t.rounds()
    total = len(rounds)
    names = {total: 'Final', total - 1: 'Semi-finals', total - 2: 'Quarter-finals'}
    return [(names.get(r, f'Round {r}'), ms) for r, ms in rounds]
