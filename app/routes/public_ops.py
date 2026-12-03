"""Public pages for the waitlist and tournaments.

The full public website is a later phase; these pages use a small shared layout
(templates/public/base.html) so guests can already join a waitlist, sign up for
a tournament and follow its schedule and results.
"""
from datetime import date, datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, abort, current_app

from app import db
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.models.waitlist import WaitlistEntry
from app.services.waitlist_service import join, WaitlistError
from app.utils.hours import venue_hours
from app.utils.rate_limit import rate_limit

public_bp = Blueprint('public', __name__)


def _day(value):
    try:
        return datetime.strptime((value or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _bookable_courts():
    return Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()


# ===========================================================================
# WAITLIST
# ===========================================================================
@public_bp.route('/waitlist', methods=['GET'])
def waitlist():
    settings = Settings.query.first()
    prefill = {
        'stadium_id': request.args.get('court', type=int),
        'day': _day(request.args.get('date')) or date.today(),
        'hour': request.args.get('hour', type=int),
        'duration': request.args.get('duration', default=1, type=int),
    }
    return render_template('public/waitlist.html', courts=_bookable_courts(), hours=venue_hours(settings),
                           prefill=prefill, today=date.today())


@public_bp.route('/waitlist', methods=['POST'])
@rate_limit(limit=8, per_seconds=600, scope='waitlist_join')
def waitlist_join():
    f = request.form
    try:
        entry, created = join(f.get('stadium_id') or None, _day(f.get('day')), f.get('start_hour'),
                              f.get('duration'), f.get('name'), f.get('phone'), f.get('note'))
    except WaitlistError as exc:
        flash(str(exc), 'warning')
        return redirect(url_for('public.waitlist', court=f.get('stadium_id') or None, date=f.get('day'),
                                hour=f.get('start_hour'), duration=f.get('duration')))
    if created:
        _tell_admins(entry)
    return redirect(url_for('public.waitlist_status', token=entry.token, new=1 if created else None))


@public_bp.route('/api/waitlist', methods=['POST'])
@rate_limit(limit=8, per_seconds=600, scope='waitlist_join')
def waitlist_join_api():
    """JSON version for the booking page: {stadium_id?, date, start_hour, duration_hours, customer_name, customer_phone}."""
    d = request.get_json(silent=True) or {}
    try:
        entry, created = join(d.get('stadium_id') or None, _day(d.get('date')), d.get('start_hour'),
                              d.get('duration_hours'), d.get('customer_name'), d.get('customer_phone'), d.get('notes'))
    except WaitlistError as exc:
        return jsonify({'success': False, 'message': str(exc)}), 400
    if created:
        _tell_admins(entry)
    return jsonify({'success': True, 'created': created, 'token': entry.token,
                    'status_url': url_for('public.waitlist_status', token=entry.token), 'entry': entry.to_dict()}), \
        201 if created else 200


def _tell_admins(entry):
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Joined the waitlist',
                      message=f"{entry.customer_name} · {entry.day:%d %b} {entry.time_label}"
                              f" · {entry.court_label or 'any court'}",
                      url='/admin/waitlist', ntype='waitlist')
    except Exception as exc:
        current_app.logger.warning('Waitlist admin notify failed: %s', exc)


def _entry_or_404(token):
    entry = WaitlistEntry.query.filter_by(token=token).first()
    if not entry:
        abort(404)
    return entry


@public_bp.route('/waitlist/<token>')
def waitlist_status(token):
    entry = _entry_or_404(token)
    position = None
    if entry.status == 'waiting':
        ahead = WaitlistEntry.query.filter(WaitlistEntry.day == entry.day, WaitlistEntry.start_hour == entry.start_hour,
                                           WaitlistEntry.status == 'waiting',
                                           WaitlistEntry.created_at < entry.created_at).count()
        position = ahead + 1
    return render_template('public/waitlist_status.html', entry=entry, position=position,
                           is_new=request.args.get('new') == '1')


@public_bp.route('/waitlist/<token>/leave', methods=['POST'])
def waitlist_leave(token):
    entry = _entry_or_404(token)
    if entry.status in ('waiting', 'notified'):
        entry.status = 'cancelled'
        db.session.commit()
        flash('You have left the waitlist.', 'success')
    return redirect(url_for('public.waitlist_status', token=token))


@public_bp.route('/waitlist/<token>/push', methods=['POST'])
def waitlist_push_subscribe(token):
    entry = _entry_or_404(token)
    data = request.get_json(silent=True) or {}
    endpoint, p256dh, auth = data.get('endpoint'), data.get('p256dh'), data.get('auth')
    if not (endpoint and p256dh and auth):
        return jsonify({'success': False, 'message': 'Missing subscription'}), 400
    from app.models.customer_push_subscription import CustomerPushSubscription
    sub = CustomerPushSubscription.query.filter_by(endpoint=endpoint).first()
    if sub:
        sub.p256dh, sub.auth = p256dh, auth
        sub.waitlist_entry_id = entry.id
    else:
        db.session.add(CustomerPushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth,
                                                waitlist_entry_id=entry.id, customer_name=entry.customer_name))
    db.session.commit()
    return jsonify({'success': True})


# ===========================================================================
# TOURNAMENTS
# ===========================================================================
def _public_tournament(tournament_id):
    from app.models.tournament import Tournament
    t = db.session.get(Tournament, tournament_id)
    if not t or t.status == 'draft':
        abort(404)
    return t


@public_bp.route('/tournaments')
def tournaments():
    from app.models.tournament import Tournament
    rows = Tournament.query.filter(Tournament.status != 'draft').order_by(Tournament.day, Tournament.start_hour).all()
    upcoming = [t for t in rows if t.status != 'finished' and t.day >= date.today()]
    results = sorted([t for t in rows if t not in upcoming], key=lambda t: t.day, reverse=True)[:12]
    return render_template('public/tournaments.html', upcoming=upcoming, results=results)


@public_bp.route('/tournaments/<int:tournament_id>')
def tournament_detail(tournament_id):
    from app.services.tournament_service import bracket
    t = _public_tournament(tournament_id)
    courts = {c.id: c for c in Stadium.query.all()}
    return render_template('public/tournament_detail.html', tr=t, entries=t.entry_map(), standings=t.standings(),
                           bracket=bracket(t) if t.format == 'knockout' else [], courts=courts,
                           champion=t.champion(), editable=False)


@public_bp.route('/tournaments/<int:tournament_id>/register', methods=['POST'])
@rate_limit(limit=6, per_seconds=600, scope='tournament_register')
def tournament_register(tournament_id):
    from app.models.tournament import TournamentEntry
    from app.services.waitlist_service import phone_key
    t = _public_tournament(tournament_id)
    back = redirect(url_for('public.tournament_detail', tournament_id=t.id) + '#signup')
    if not t.registration_open:
        flash('Sign-ups for this tournament are closed.', 'warning')
        return back
    f = request.form
    p1 = (f.get('player1') or '').strip()[:100]
    p2 = (f.get('player2') or '').strip()[:100]
    phone = (f.get('phone') or '').strip()[:20]
    if not p1 or len(phone_key(phone)) < 7 or (t.is_team_format and not p2):
        flash('Please fill in the names and a phone number.', 'warning')
        return back
    for e in t.active_entries:
        if e.phone and phone_key(e.phone) == phone_key(phone):
            flash('You are already signed up with this phone number.', 'info')
            return back
    entry = TournamentEntry(tournament_id=t.id, player1=p1, player2=p2 if t.is_team_format else None,
                            phone=phone, level=(f.get('level') or '').strip()[:60] or None, source='website')
    db.session.add(entry)
    db.session.commit()
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Tournament sign-up', message=f'{entry.display_name} · {t.name}',
                      url=f'/admin/tournaments/{t.id}', ntype='tournament')
    except Exception as exc:
        current_app.logger.warning('Tournament notify failed: %s', exc)
    fee = f' The entry fee of {t.entry_fee:,} IQD is paid at the venue.' if t.entry_fee else ''
    flash(f"You're in, {p1}! See you on {t.day:%A %d %B}.{fee}", 'success')
    return back


# Membership card pages register on this blueprint too.
from app.routes import member_card  # noqa: E402,F401
from app.routes import public_lessons  # noqa: E402,F401
