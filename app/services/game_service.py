"""Find me a game (website): open a game, others join, the fourth player books the court.

All times are venue time. A game is for one venue day + start hour; hours after midnight belong
to the evening before, exactly like the booking page (get_midnight_save_date).
"""
from datetime import datetime, time, timedelta

from app import db
from app.models.booking import Booking
from app.models.open_game import OpenGame, OpenGamePlayer, PLAYERS_NEEDED, LEVELS
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.services import site_extras


class GameError(Exception):
    """Carries a website text key."""


def _digits(phone):
    return ''.join(ch for ch in (phone or '') if ch.isdigit())


def _booking_helpers():
    from app.routes import booking as bk
    return bk


def start_at(day, hour, settings=None):
    bk = _booking_helpers()
    save_date = bk.get_midnight_save_date(day, hour, settings or Settings.query.first())
    return datetime.combine(save_date, time(hour=hour))


def days_ahead():
    bk = _booking_helpers()
    today = site_extras.now().date()
    return [today + timedelta(days=i) for i in range(bk.BOOKING_DAYS_AHEAD)]


def open_hours(settings=None):
    bk = _booking_helpers()
    s = settings or Settings.query.first()
    return bk.build_hours_list(s.opening_hour if s else 8, s.closing_hour if s else 1)


def _courts():
    return Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()


def free_court(day, hour, hours=1, settings=None):
    """First court with no booking and no closure for the whole game, or None."""
    bk = _booking_helpers()
    from app.services.slots import find_block
    s = settings or Settings.query.first()
    begin = start_at(day, hour, s)
    wanted = {((begin + timedelta(hours=i)).date(), (begin + timedelta(hours=i)).hour) for i in range(hours)}
    for court in _courts():
        if find_block(court.id, begin, hours):
            continue
        if any(wanted & set(bk.booking_record_slots(b)) for b in bk.get_blocking_bookings(court.id, begin.date())):
            continue
        return court
    return None


def price(court, hour, hours, settings=None):
    """(full price, price after the quiet-hours discount) for the court, like the booking page."""
    bk = _booking_helpers()
    from app.services.slots import court_price
    s = settings or Settings.query.first()
    per_hour = court_price(court, s)
    pct = bk.setting_int(s.discount_percentage, 0) if s else 0
    ds = bk.setting_int(s.discount_start_hour, 12) if s else 12
    de = bk.setting_int(s.discount_end_hour, 16) if s else 16
    total = 0.0
    for h in bk.hours_covered(hour, hours):
        total += per_hour * (1 - pct / 100) if pct and bk.is_discount_hour(h, ds, de) else per_hour
    return per_hour * hours, int(round(total)), (pct if total < per_hour * hours else 0)


def expire_old(now=None):
    """Open games whose start time has passed are closed (called whenever the list is shown)."""
    now = (now or site_extras.now()).replace(tzinfo=None)
    s = Settings.query.first()
    changed = 0
    for game in OpenGame.query.filter_by(status='open').all():
        if start_at(game.day, game.hour, s) <= now:
            game.status = 'expired'
            changed += 1
    if changed:
        db.session.commit()
    return changed


def upcoming():
    expire_old()
    return (OpenGame.query.filter_by(status='open')
            .order_by(OpenGame.day, OpenGame.hour, OpenGame.id).limit(40).all())


def _check_player(name, phone):
    name = (name or '').strip()[:100]
    if len(name) < 2:
        raise GameError('ws_err_name')
    if len(_digits(phone)) < 7:
        raise GameError('ws_err_phone')
    return name, (phone or '').strip()[:20]


def create(day, hour, hours, level, name, phone):
    s = Settings.query.first()
    name, phone = _check_player(name, phone)
    if day not in days_ahead() or hour not in open_hours(s) or hours not in (1, 2) or level not in LEVELS:
        raise GameError('ws_game_err_time')
    if hours == 2 and (hour + 1) % 24 not in open_hours(s):
        raise GameError('ws_game_err_time')
    if start_at(day, hour, s) <= site_extras.now().replace(tzinfo=None):
        raise GameError('ws_game_err_past')
    if free_court(day, hour, hours, s) is None:
        raise GameError('ws_game_err_full')
    mine = (OpenGamePlayer.query.join(OpenGame).filter(OpenGame.status == 'open', OpenGamePlayer.is_host.is_(True))
            .all())
    if sum(1 for p in mine if _digits(p.phone) == _digits(phone)) >= 3:
        raise GameError('ws_game_err_many')
    game = OpenGame(day=day, hour=hour, hours=hours, level=level, status='open')
    host = OpenGamePlayer(name=name, phone=phone, is_host=True)
    game.players.append(host)
    db.session.add(game)
    db.session.commit()
    return host


def join(game, name, phone):
    """Add a player. The fourth player books the court (or marks the game 'no_court')."""
    expire_old()
    name, phone = _check_player(name, phone)
    if game.status != 'open':
        raise GameError('ws_game_err_closed')
    if any(_digits(p.phone) == _digits(phone) for p in game.players):
        raise GameError('ws_game_err_joined')
    if len(game.players) >= PLAYERS_NEEDED:
        raise GameError('ws_game_err_closed')
    player = OpenGamePlayer(name=name, phone=phone)
    game.players.append(player)
    db.session.commit()
    if len(game.players) >= PLAYERS_NEEDED:
        _book(game)
    return player


def _book(game):
    """Four players: book the first free court as a pending request the venue confirms."""
    s = Settings.query.first()
    court = free_court(game.day, game.hour, game.hours, s)
    host = next((p for p in game.players if p.is_host), game.players[0])
    from app.routes.booking import safe_notify_admins
    if court is None:
        game.status = 'no_court'
        db.session.commit()
        safe_notify_admins(title='Matchmake: four players, no free court',
                           message=f'{game.day} {game.hour}:00 · call {host.name} ({host.phone})',
                           url='/admin/pending-bookings', ntype='booking_created')
        return None
    begin = start_at(game.day, game.hour, s)
    full, final, pct = price(court, game.hour, game.hours, s)
    roster = '; '.join(f'{p.name} {p.phone}' for p in game.players)
    booking = Booking(stadium_id=court.id, customer_name=host.name, customer_phone=host.phone,
                      date=begin.date(), start_time=begin.time(), end_time=(begin + timedelta(hours=game.hours)).time(),
                      duration_hours=game.hours, original_price=full, discount_percentage=pct,
                      discount_amount=int(round(full - final)), final_price=final, status='pending', source='website',
                      notes=f'Matchmake (level {game.level}). Players: {roster}. Split four ways: '
                            f'{int(round(final / 4)):,} IQD each.')
    db.session.add(booking)
    db.session.flush()
    game.status = 'booked'
    game.booking_id = booking.id
    db.session.commit()
    safe_notify_admins(title='Matchmake: court request from four players',
                       message=f'{court.name} · {booking.code} · {host.name}',
                       url=f'/admin/booking/{booking.id}', ntype='booking_created')
    return booking


def leave(player):
    """A player leaves an open game; the host leaving cancels it."""
    game = player.game
    if game.status != 'open':
        raise GameError('ws_game_err_closed')
    if player.is_host:
        game.status = 'cancelled'
    else:
        db.session.delete(player)
    db.session.commit()
