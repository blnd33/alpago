"""Find me a game (/play): open a game, others join, the fourth player books the court.
Switched on/off in Admin > Website > Extras."""
from datetime import date

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session

from app import db
from app.models.booking import Booking
from app.models.open_game import OpenGame, OpenGamePlayer, LEVELS, PLAYERS_NEEDED
from app.services import game_service as gs
from app.services import site_extras
from app.utils.rate_limit import rate_limit

play_bp = Blueprint('play', __name__)


def _msg(key):
    from app.services import site_content
    from app.translations import get_translation
    lang = session.get('lang', 'en')
    return site_content.text(key, lang) or get_translation(key, lang)


def _games_on():
    if not site_extras.flag('x_games_on'):
        abort(404)


# ---------------------------------------------------------------------------
# Find me a game
# ---------------------------------------------------------------------------
@play_bp.route('/play')
def games():
    _games_on()
    from app.models.settings import Settings
    s = Settings.query.first()
    rows = gs.upcoming()
    hours = gs.open_hours(s)
    return render_template('public/play.html', games=rows, days=gs.days_ahead(), hours=hours, levels=LEVELS,
                           needed=PLAYERS_NEEDED, today=site_extras.now().date(),
                           prices={g.id: gs.price(None, g.hour, g.hours, s)[1] for g in rows})


@play_bp.route('/play/new', methods=['POST'])
@rate_limit(limit=6, per_seconds=600, scope='open_game_new')
def game_new():
    _games_on()
    f = request.form
    if f.get('website'):            # honeypot: real visitors never fill this hidden field
        return redirect(url_for('play.games'))
    try:
        day = date.fromisoformat(f.get('day') or '')
        host = gs.create(day, int(f.get('hour', -1)), int(f.get('hours', 1)), int(f.get('level', 2)),
                         f.get('name'), f.get('phone'))
    except (ValueError, TypeError):
        flash(_msg('ws_game_err_time'), 'error')
        return redirect(url_for('play.games') + '#start')
    except gs.GameError as exc:
        flash(_msg(str(exc)), 'error')
        return redirect(url_for('play.games') + '#start')
    return redirect(url_for('play.game_status', token=host.token, new=1))


@play_bp.route('/play/<token>/join', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='open_game_join')
def game_join(token):
    _games_on()
    game = OpenGame.query.filter_by(token=token).first_or_404()
    if request.form.get('website'):
        return redirect(url_for('play.games'))
    try:
        player = gs.join(game, request.form.get('name'), request.form.get('phone'))
    except gs.GameError as exc:
        flash(_msg(str(exc)), 'error')
        return redirect(url_for('play.games') + f'#game-{game.id}')
    return redirect(url_for('play.game_status', token=player.token))


@play_bp.route('/play/me/<token>')
def game_status(token):
    _games_on()
    player = OpenGamePlayer.query.filter_by(token=token).first_or_404()
    gs.expire_old()
    game = player.game
    booking = db.session.get(Booking, game.booking_id) if game.booking_id else None
    share = url_for('play.games', _external=True) + f'#game-{game.id}'
    resp = render_template('public/play_status.html', me=player, game=game, booking=booking, share=share,
                           needed=PLAYERS_NEEDED, is_new=request.args.get('new') == '1',
                           each=gs.price(None, game.hour, game.hours)[1] // PLAYERS_NEEDED)
    return resp, 200, {'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex'}


@play_bp.route('/play/me/<token>/leave', methods=['POST'])
def game_leave(token):
    _games_on()
    player = OpenGamePlayer.query.filter_by(token=token).first_or_404()
    was_host = player.is_host
    try:
        gs.leave(player)
    except gs.GameError as exc:
        flash(_msg(str(exc)), 'error')
        return redirect(url_for('play.game_status', token=token))
    flash(_msg('ws_game_cancelled' if was_host else 'ws_game_left'), 'success')
    return redirect(url_for('play.games'))
