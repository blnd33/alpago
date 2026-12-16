"""Venue operations pages on the admin blueprint.

Court closures, the waitlist, recurring bookings, tournaments and low-stock alerts.
Kept out of admin.py (already ~3,000 lines); routes register on the same
`admin` blueprint, so endpoints are `admin.<name>` like every other admin page.
"""
from datetime import date, datetime, time, timedelta

from flask import render_template, request, redirect, url_for, flash, jsonify, abort
from flask_login import login_required, current_user

from app import db
from app.models.booking import Booking
from app.models.court_block import CourtBlock
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.routes.admin import admin_bp
from app.services.activity_service import log_activity
from app.utils.hours import venue_hours
from app.utils.permissions import permission_required
from app.utils.formatting import format_clock


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _parse_day(value, default=None):
    try:
        return datetime.strptime((value or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return default


def _int(value, default=None, lo=None, hi=None):
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        return default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def _log(action, entity_type, entity_id, title, note='', amount=None):
    try:
        log_activity(action=action, entity_type=entity_type, entity_id=entity_id, title=title,
                     note=note, amount=amount, payment_method='system')
    except Exception as exc:  # activity log is best effort
        print('Activity log error:', exc)


def _courts():
    return Stadium.query.filter_by(is_active=True).order_by(Stadium.sort_order, Stadium.id).all()


def _hour_options():
    return list(range(24))


# ===========================================================================
# COURT CLOSURES
# ===========================================================================
def bookings_inside(block):
    """Active bookings that overlap a closure (so staff can move or cancel them)."""
    from app.services.slots import booking_span, ACTIVE_BOOKING_STATUSES
    q = Booking.query.filter(
        Booking.date.between(block.start_at.date() - timedelta(days=1), block.end_at.date()),
        Booking.status.in_(ACTIVE_BOOKING_STATUSES),
    )
    if block.stadium_id:
        q = q.filter(Booking.stadium_id == block.stadium_id)
    out = []
    for b in q.order_by(Booking.date, Booking.start_time).all():
        if not b.start_time:
            continue
        start, end = booking_span(b)
        if start < block.end_at and block.start_at < end:
            out.append(b)
    return out


@admin_bp.route('/court-closures', methods=['GET'])
@login_required
@permission_required('can_manage_stadiums')
def court_closures():
    now = datetime.now()
    # Courts held for coach lessons are managed on the Lessons page.
    not_lesson = CourtBlock.lesson_id.is_(None)
    upcoming = CourtBlock.query.filter(CourtBlock.end_at > now, not_lesson).order_by(CourtBlock.start_at).all()
    past = CourtBlock.query.filter(CourtBlock.end_at <= now, not_lesson).order_by(CourtBlock.end_at.desc()).limit(15).all()
    affected = []
    seen = set()
    for blk in upcoming:
        for b in bookings_inside(blk):
            if b.id not in seen:
                seen.add(b.id)
                affected.append((b, blk))
    settings = Settings.query.first()
    hours = venue_hours(settings)
    return render_template('admin/court_closures.html', upcoming=upcoming, past=past, affected=affected,
                           courts=_courts(), hours=_hour_options(), today=date.today(),
                           default_start=hours[0] if hours else 8, default_end=(hours[-1] + 1) % 24 if hours else 23)


@admin_bp.route('/court-closures', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def add_court_closure():
    f = request.form
    court_id = _int(f.get('stadium_id'))
    start_day = _parse_day(f.get('start_date'))
    end_day = _parse_day(f.get('end_date')) or start_day
    start_hour = _int(f.get('start_hour'), 0, 0, 23)
    end_hour = _int(f.get('end_hour'), 0, 0, 24)
    reason = (f.get('reason') or '').strip()[:200] or None
    kind = f.get('kind') if f.get('kind') in ('maintenance', 'event') else 'maintenance'

    if not start_day:
        flash('Choose the day the closure starts.', 'warning')
        return redirect(url_for('admin.court_closures'))
    if court_id and not db.session.get(Stadium, court_id):
        flash('That court no longer exists.', 'warning')
        return redirect(url_for('admin.court_closures'))

    start_at = datetime.combine(start_day, time(hour=start_hour))
    end_at = datetime.combine(end_day, time()) + timedelta(hours=end_hour)
    if end_at <= start_at:
        flash('The closure must end after it starts. For a closure past midnight, set the end date to the next day.',
              'warning')
        return redirect(url_for('admin.court_closures'))
    if end_at - start_at > timedelta(days=60):
        flash('A closure can last at most 60 days.', 'warning')
        return redirect(url_for('admin.court_closures'))

    block = CourtBlock(stadium_id=court_id or None, start_at=start_at, end_at=end_at, reason=reason, kind=kind,
                       created_by=current_user.id)
    db.session.add(block)
    db.session.commit()

    where = block.court_name or 'All courts'
    _log('add_court_closure', 'court_block', block.id, 'Closed court',
         f"{where} | {format_clock(start_at, '%Y-%m-%d')} → {format_clock(end_at, '%Y-%m-%d')} | {reason or kind}")
    clash = bookings_inside(block)
    if clash:
        flash(f'{where} closed. {len(clash)} existing booking(s) fall inside this closure. '
              f'They are listed below: move or cancel them.', 'warning')
    else:
        flash(f'{where} closed from {format_clock(start_at, "%d %b")} to {format_clock(end_at, "%d %b")}.', 'success')
    return redirect(url_for('admin.court_closures'))


@admin_bp.route('/court-closures/<int:block_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def delete_court_closure(block_id):
    block = db.session.get(CourtBlock, block_id) or abort(404)
    if block.tournament_id:
        flash('This closure belongs to a tournament. Change it from the tournament page.', 'warning')
        return redirect(url_for('admin.court_closures'))
    if block.lesson_id:
        flash('This court is held for a coach session. Cancel the session on the Coach sessions page.', 'warning')
        return redirect(url_for('admin.court_closures'))
    info = (block.stadium_id, block.start_at, block.end_at)
    where = block.court_name or 'All courts'
    db.session.delete(block)
    db.session.commit()
    _log('delete_court_closure', 'court_block', block_id, 'Reopened court', where)
    # Reopened hours may be exactly what someone on the waitlist wants.
    from app.services.waitlist_service import check_waitlist_between
    notified = check_waitlist_between(info[0], info[1], info[2])
    msg = f'{where} reopened.'
    if notified:
        msg += f' {notified} guest(s) on the waitlist were told the slot is free.'
    flash(msg, 'success')
    return redirect(url_for('admin.court_closures'))


# ===========================================================================
# WAITLIST
# ===========================================================================
@admin_bp.route('/waitlist')
@login_required
@permission_required('can_manage_bookings')
def waitlist():
    from app.models.waitlist import WaitlistEntry
    from app.services.waitlist_service import whatsapp_url
    view = request.args.get('view', 'active')
    q = WaitlistEntry.query
    if view == 'active':
        q = q.filter(WaitlistEntry.status.in_(('waiting', 'notified')), WaitlistEntry.day >= date.today()) \
             .order_by(WaitlistEntry.day, WaitlistEntry.start_hour, WaitlistEntry.created_at)
    elif view == 'booked':
        q = q.filter(WaitlistEntry.status == 'booked').order_by(WaitlistEntry.day.desc())
    else:
        q = q.order_by(WaitlistEntry.created_at.desc())
    entries = q.limit(300).all()
    settings = Settings.query.first()
    site = (settings.site_name if settings else None) or 'Alpago'
    links = {e.id: whatsapp_url(e, site_name=site) for e in entries if e.display_status in ('waiting', 'notified')}
    return render_template('admin/waitlist.html', entries=entries, view=view, links=links, courts=_courts(),
                           hours=venue_hours(settings), today=date.today())


@admin_bp.route('/waitlist', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def add_waitlist_entry():
    from app.services.waitlist_service import join, WaitlistError
    f = request.form
    try:
        entry, created = join(f.get('stadium_id') or None, _parse_day(f.get('day')), f.get('start_hour'),
                              f.get('duration'), f.get('name'), f.get('phone'), f.get('note'), source='admin',
                              require_taken=False)
    except WaitlistError as exc:
        flash(str(exc), 'warning')
        return redirect(url_for('admin.waitlist'))
    if created:
        _log('add_waitlist', 'waitlist', entry.id, 'Added to waitlist',
             f'{entry.customer_name} | {entry.day} {entry.time_label} | {entry.court_label or "any court"}')
        flash(f'{entry.customer_name} added to the waitlist.', 'success')
    else:
        flash(f'{entry.customer_name} is already waiting for that slot.', 'info')
    return redirect(url_for('admin.waitlist'))


@admin_bp.route('/waitlist/<int:entry_id>/status', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def update_waitlist_entry(entry_id):
    from app.models.waitlist import WaitlistEntry
    entry = db.session.get(WaitlistEntry, entry_id) or abort(404)
    new_status = request.form.get('status')
    if new_status not in ('waiting', 'booked', 'cancelled'):
        abort(400)
    entry.status = new_status
    db.session.commit()
    _log('update_waitlist', 'waitlist', entry.id, f'Waitlist entry {new_status}', entry.customer_name)
    labels = {'booked': 'marked as booked', 'cancelled': 'removed from the waitlist', 'waiting': 'back on the waitlist'}
    flash(f'{entry.customer_name} {labels[new_status]}.', 'success')
    return redirect(request.referrer or url_for('admin.waitlist'))


@admin_bp.route('/waitlist/<int:entry_id>/check', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def check_waitlist_entry(entry_id):
    """Look again: if the slot is free now, notify the guest."""
    from app.models.waitlist import WaitlistEntry
    from app.services.waitlist_service import free_court_for, notify_entry
    entry = db.session.get(WaitlistEntry, entry_id) or abort(404)
    court = free_court_for(entry)
    if court:
        pushed = notify_entry(entry, court, tell_admins=False)
        flash(f'The slot is free on {court.name}. '
              + ('A notification was sent to the guest.' if pushed else 'Send the WhatsApp message to let them know.'),
              'success')
    else:
        flash('That slot is still taken.', 'info')
    return redirect(url_for('admin.waitlist'))


# ===========================================================================
# RECURRING BOOKINGS
# ===========================================================================
def _series_form():
    f = request.form if request.form else (request.get_json(silent=True) or {})
    return {
        'stadium_id': _int(f.get('stadium_id')),
        'first_day': _parse_day(f.get('first_day')),
        'start_hour': _int(f.get('start_hour'), None, 0, 23),
        'duration': _int(f.get('duration'), 1, 1, 4),
        'weeks': _int(f.get('weeks'), 8, 1, 52),
        'name': (f.get('customer_name') or '').strip()[:100],
        'phone': (f.get('customer_phone') or '').strip()[:20],
        'price': _int(f.get('price_per_session'), 0, 0),
        'status': 'pending' if f.get('status') == 'pending' else 'confirmed',
        'notes': (f.get('notes') or '').strip()[:500] or None,
    }


def _series_errors(data):
    if not data['stadium_id'] or not db.session.get(Stadium, data['stadium_id']):
        return 'Choose a court.'
    if not data['first_day']:
        return 'Choose the first date.'
    if data['start_hour'] is None:
        return 'Choose a start time.'
    return None


@admin_bp.route('/recurring')
@login_required
@permission_required('can_manage_bookings')
def booking_series_list():
    from app.models.booking_series import BookingSeries
    series = BookingSeries.query.order_by(BookingSeries.status, BookingSeries.created_at.desc()).all()
    settings = Settings.query.first()
    return render_template('admin/booking_series.html', series=series, courts=_courts(),
                           hours=venue_hours(settings), today=date.today(), settings=settings)


@admin_bp.route('/api/recurring/preview', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def booking_series_preview():
    from app.services.series_service import plan
    from app.services.slots import quote, court_price
    data = _series_form()
    err = _series_errors(data)
    if err:
        return jsonify({'success': False, 'message': err}), 400
    settings = Settings.query.first()
    court = db.session.get(Stadium, data['stadium_id'])
    rows = plan(court.id, data['first_day'], data['start_hour'], data['duration'], data['weeks'], settings)
    price = data['price'] or quote(data['start_hour'], data['duration'], settings, court_price(court, settings))[1]
    reasons = {'booked': 'Court already booked', 'closed': 'Court closed', 'past': 'In the past'}
    out = []
    for r in rows:
        detail = None
        if r['booking'] is not None:
            detail = f"{r['booking'].code} · {r['booking'].customer_name}"
        elif r['block'] is not None:
            detail = r['block'].reason or 'Closure'
        out.append({'date': r['day'].isoformat(), 'label': r['day'].strftime('%a %d %b %Y'), 'ok': r['ok'],
                    'reason': reasons.get(r['reason']), 'detail': detail})
    free = sum(1 for r in rows if r['ok'])
    return jsonify({'success': True, 'rows': out, 'free': free, 'skipped': len(rows) - free,
                    'price_per_session': int(price), 'total': int(price) * free,
                    'weekday': data['first_day'].strftime('%A')})


@admin_bp.route('/recurring', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def create_booking_series():
    from app.services.series_service import create
    data = _series_form()
    err = _series_errors(data) or (None if data['name'] and data['phone'] else "Enter the customer's name and phone.")
    if err:
        flash(err, 'warning')
        return redirect(url_for('admin.booking_series_list'))
    court = db.session.get(Stadium, data['stadium_id'])
    series, created, skipped = create(court, data['name'], data['phone'], data['first_day'], data['start_hour'],
                                      data['duration'], data['weeks'], price_per_session=data['price'] or None,
                                      status=data['status'], notes=data['notes'], user_id=current_user.id)
    _log('create_series', 'booking_series', series.id, 'Created recurring booking',
         f'{series.customer_name} | {series.summary} | {len(created)} booked, {len(skipped)} skipped')
    msg = f'{len(created)} weekly booking(s) created for {series.customer_name}.'
    if skipped:
        msg += f' {len(skipped)} week(s) skipped because the court was taken or closed.'
    flash(msg, 'warning' if skipped else 'success')
    return redirect(url_for('admin.booking_series_detail', series_id=series.id))


@admin_bp.route('/recurring/<int:series_id>')
@login_required
@permission_required('can_manage_bookings')
def booking_series_detail(series_id):
    from app.models.booking_series import BookingSeries
    from app.services.series_service import weeks_overview
    series = db.session.get(BookingSeries, series_id) or abort(404)
    weeks = weeks_overview(series)
    total = sum((w['booking'].final_price or 0) for w in weeks
                if w['booking'] and w['booking'].status in ('pending', 'confirmed', 'completed', 'pending_cancel'))
    return render_template('admin/booking_series_detail.html', series=series, weeks=weeks, total=total,
                           today=date.today())


@admin_bp.route('/recurring/<int:series_id>/cancel', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def cancel_booking_series(series_id):
    from app.models.booking_series import BookingSeries
    from app.services.series_service import cancel_from
    series = db.session.get(BookingSeries, series_id) or abort(404)
    from_day = _parse_day(request.form.get('from_day'), date.today())
    n = cancel_from(series, max(from_day, date.today()))
    _log('cancel_series', 'booking_series', series.id, 'Cancelled recurring booking',
         f'{series.customer_name} | {n} booking(s) from {from_day}')
    flash(f'{n} booking(s) cancelled from {from_day:%d %b}.', 'success')
    return redirect(url_for('admin.booking_series_detail', series_id=series.id))


@admin_bp.route('/recurring/<int:series_id>/extend', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def extend_booking_series(series_id):
    from app.models.booking_series import BookingSeries
    from app.services.series_service import extend
    series = db.session.get(BookingSeries, series_id) or abort(404)
    extra = _int(request.form.get('weeks'), 4, 1, 26)
    created, skipped = extend(series, extra, user_id=current_user.id)
    _log('extend_series', 'booking_series', series.id, 'Extended recurring booking',
         f'{series.customer_name} | +{extra} weeks | {created} booked')
    msg = f'Added {created} more week(s).'
    if skipped:
        msg += f' {skipped} skipped because the court was taken or closed.'
    flash(msg, 'warning' if skipped else 'success')
    return redirect(url_for('admin.booking_series_detail', series_id=series.id))


# ===========================================================================
# TOURNAMENTS
# ===========================================================================
def _tournament_or_404(tournament_id):
    from app.models.tournament import Tournament
    return db.session.get(Tournament, tournament_id) or abort(404)


@admin_bp.route('/tournaments')
@login_required
@permission_required('can_manage_bookings')
def tournaments():
    from app.models.tournament import Tournament
    rows = Tournament.query.order_by(Tournament.day.desc(), Tournament.id.desc()).all()
    upcoming = [t for t in rows if t.day >= date.today() and t.status != 'finished']
    upcoming.sort(key=lambda t: (t.day, t.start_hour))
    past = [t for t in rows if t not in upcoming]
    return render_template('admin/tournaments.html', upcoming=upcoming, past=past)


def _apply_tournament_form(t, f):
    from app.models.tournament import FORMATS
    t.name = (f.get('name') or '').strip()[:120]
    t.format = f.get('format') if f.get('format') in FORMATS else 'americano'
    t.description = (f.get('description') or '').strip()[:4000] or None
    t.day = _parse_day(f.get('day'), t.day)
    t.start_hour = _int(f.get('start_hour'), 19, 0, 23)
    t.end_hour = _int(f.get('end_hour'), 23, 0, 23)
    t.court_ids = ','.join(str(i) for i in sorted({_int(v) for v in f.getlist('court_ids') if _int(v)}))
    t.block_courts = f.get('block_courts') in ('on', '1', 'true')
    t.points_per_match = _int(f.get('points_per_match'), 24, 4, 99)
    t.max_entries = _int(f.get('max_entries'), 16, 2, 128)
    t.entry_fee = _int(f.get('entry_fee'), 0, 0)
    t.level = (f.get('level') or '').strip()[:60] or None
    if not t.name:
        return 'Give the tournament a name.'
    if not t.day:
        return 'Choose the date.'
    return None


@admin_bp.route('/tournaments/new', methods=['GET', 'POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_new():
    from app.models.tournament import Tournament
    from app.services.tournament_service import sync_blocks
    t = Tournament(day=date.today() + timedelta(days=7), start_hour=19, end_hour=23, points_per_match=24,
                   max_entries=16, entry_fee=0, block_courts=True, format='americano', status='draft',
                   court_ids=','.join(str(c.id) for c in _courts()))
    if request.method == 'POST':
        err = _apply_tournament_form(t, request.form)
        if err:
            flash(err, 'warning')
        else:
            t.status = 'open' if request.form.get('publish') == '1' else 'draft'
            t.created_by = current_user.id
            db.session.add(t)
            db.session.flush()
            sync_blocks(t)
            db.session.commit()
            _log('create_tournament', 'tournament', t.id, 'Created tournament', f'{t.name} | {t.day} | {t.format}')
            flash(f'{t.name} created.' + (' Sign-ups are open.' if t.status == 'open' else ' It is a draft until you open sign-ups.'),
                  'success')
            return redirect(url_for('admin.tournament_detail', tournament_id=t.id))
    settings = Settings.query.first()
    return render_template('admin/tournament_form.html', tr=t, courts=_courts(), hours=_hour_options(), is_new=True,
                           settings=settings)


@admin_bp.route('/tournaments/<int:tournament_id>/edit', methods=['GET', 'POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_edit(tournament_id):
    from app.services.tournament_service import sync_blocks
    t = _tournament_or_404(tournament_id)
    if request.method == 'POST':
        old_format = t.format
        err = _apply_tournament_form(t, request.form)
        if not err and old_format != t.format and t.has_draw:
            err = 'Clear the draw before changing the format.'
            t.format = old_format
        if err:
            db.session.rollback()
            flash(err, 'warning')
            return redirect(url_for('admin.tournament_edit', tournament_id=t.id))
        sync_blocks(t)
        db.session.commit()
        flash('Tournament saved.', 'success')
        return redirect(url_for('admin.tournament_detail', tournament_id=t.id))
    return render_template('admin/tournament_form.html', tr=t, courts=_courts(), hours=_hour_options(), is_new=False,
                           settings=Settings.query.first())


@admin_bp.route('/tournaments/<int:tournament_id>')
@login_required
@permission_required('can_manage_bookings')
def tournament_detail(tournament_id):
    from app.services.tournament_service import suggested_rounds, bracket
    t = _tournament_or_404(tournament_id)
    return render_template('admin/tournament_detail.html', tr=t, entries=t.entry_map(),
                           standings=t.standings(), bracket=bracket(t) if t.format == 'knockout' else [],
                           suggested=suggested_rounds(t) if len(t.active_entries) >= 2 else 0,
                           courts={c.id: c for c in _courts()}, champion=t.champion())


@admin_bp.route('/tournaments/<int:tournament_id>/status', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_status(tournament_id):
    from app.models.tournament import STATUSES
    from app.services.tournament_service import sync_blocks
    t = _tournament_or_404(tournament_id)
    new = request.form.get('status')
    if new not in STATUSES:
        abort(400)
    t.status = new
    sync_blocks(t)
    db.session.commit()
    _log('tournament_status', 'tournament', t.id, f'Tournament {new}', t.name)
    flash({'open': 'Sign-ups are open.', 'closed': 'Sign-ups are closed.', 'draft': 'Back to draft: hidden from the website.',
           'live': 'Tournament is live.', 'finished': 'Tournament finished.'}[new], 'success')
    return redirect(url_for('admin.tournament_detail', tournament_id=t.id))


@admin_bp.route('/tournaments/<int:tournament_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_delete(tournament_id):
    t = _tournament_or_404(tournament_id)
    name = t.name
    db.session.delete(t)
    db.session.commit()
    _log('delete_tournament', 'tournament', tournament_id, 'Deleted tournament', name)
    flash(f'{name} deleted. Its court closures were removed.', 'success')
    return redirect(url_for('admin.tournaments'))


@admin_bp.route('/tournaments/<int:tournament_id>/entries', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_entry_add(tournament_id):
    from app.models.tournament import TournamentEntry
    t = _tournament_or_404(tournament_id)
    f = request.form
    p1 = (f.get('player1') or '').strip()[:100]
    p2 = (f.get('player2') or '').strip()[:100] or None
    if not p1 or (t.is_team_format and not p2):
        flash('Enter both players of the team.' if t.is_team_format else 'Enter the player name.', 'warning')
        return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#entries')
    e = TournamentEntry(tournament_id=t.id, player1=p1, player2=p2 if t.is_team_format else None,
                        team_name=(f.get('team_name') or '').strip()[:100] or None,
                        phone=(f.get('phone') or '').strip()[:20] or None, level=(f.get('level') or '').strip()[:60] or None,
                        seed=_int(f.get('seed')), paid=f.get('paid') in ('on', '1'), source='admin')
    db.session.add(e)
    db.session.commit()
    msg = f'{e.display_name} added.'
    if len(t.active_entries) > t.max_entries:
        msg += f' Note: that is more than the {t.max_entries} places you set.'
    if t.has_draw:
        msg += ' Make the draw again to include them.'
    flash(msg, 'success')
    return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#entries')


@admin_bp.route('/tournaments/<int:tournament_id>/entries/<int:entry_id>', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_entry_update(tournament_id, entry_id):
    from app.models.tournament import TournamentEntry
    t = _tournament_or_404(tournament_id)
    e = db.session.get(TournamentEntry, entry_id)
    if not e or e.tournament_id != t.id:
        abort(404)
    action = request.form.get('action')
    if action == 'paid':
        e.paid = not e.paid
    elif action == 'withdraw':
        if t.has_draw and not t.has_results:
            flash('Withdrawn. Make the draw again so the schedule no longer includes them.', 'warning')
        e.status = 'withdrawn'
    elif action == 'restore':
        e.status = 'registered'
    elif action == 'seed':
        e.seed = _int(request.form.get('seed'))
    elif action == 'delete':
        if t.has_draw:
            flash('This entry is in the draw. Withdraw it instead.', 'warning')
            return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#entries')
        db.session.delete(e)
    else:
        abort(400)
    db.session.commit()
    return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#entries')


@admin_bp.route('/tournaments/<int:tournament_id>/draw', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_draw(tournament_id):
    from app.services.tournament_service import generate_draw, DrawError
    t = _tournament_or_404(tournament_id)
    if request.form.get('action') == 'clear':
        if t.has_results:
            flash('Results are already in. Clear the scores first.', 'warning')
        else:
            for m in list(t.matches):
                db.session.delete(m)
            db.session.commit()
            flash('Draw cleared.', 'success')
        return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#draw')
    try:
        n = generate_draw(t, rounds=_int(request.form.get('rounds'), None, 1, 30))
    except DrawError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#draw')
    _log('tournament_draw', 'tournament', t.id, 'Made tournament draw', f'{t.name} | {n} matches')
    flash(f'Draw made: {n} matches.', 'success')
    return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + '#draw')


@admin_bp.route('/tournaments/<int:tournament_id>/matches/<int:match_id>', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def tournament_score(tournament_id, match_id):
    from app.models.tournament import TournamentMatch
    from app.services.tournament_service import record_score, americano_warning, DrawError
    t = _tournament_or_404(tournament_id)
    m = db.session.get(TournamentMatch, match_id)
    if not m or m.tournament_id != t.id:
        abort(404)
    clear = request.form.get('action') == 'clear'
    a = None if clear else _int(request.form.get('score_a'))
    b = None if clear else _int(request.form.get('score_b'))
    if not clear and (a is None or b is None):
        flash('Enter both scores.', 'warning')
    else:
        try:
            record_score(t, m, a, b)
            warn = americano_warning(t, a, b)
            if warn:
                flash(warn, 'warning')
        except DrawError as exc:
            db.session.rollback()
            flash(str(exc), 'warning')
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': True})
    return redirect(url_for('admin.tournament_detail', tournament_id=t.id) + f'#m{m.id}')
