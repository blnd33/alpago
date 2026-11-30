import os

from flask import (Blueprint, render_template, session, redirect, request, url_for, flash,
                   send_from_directory, current_app, make_response)
from app import db
from app.models.stadium import Stadium
from app.models.coach import Coach
from app.models.coach_training_request import CoachTrainingRequest
from app.utils.rate_limit import rate_limit

main_bp = Blueprint('main', __name__)

SUPPORTED_LANGUAGES = ('en', 'ar', 'ku')


# ---------------------------------------------------------------------------
# Public pages. The full Alpago website is built in the next phase; until then
# these render the branded "opening soon" page (templates/public/*).
# ---------------------------------------------------------------------------
@main_bp.route('/')
def index():
    courts = Stadium.query.filter_by(is_active=True).order_by(Stadium.sort_order, Stadium.id).all()
    return render_template('main/index.html', courts=courts)


@main_bp.route('/about')
def about():
    return render_template('main/index.html', courts=[])


@main_bp.route('/contact')
def contact():
    return render_template('main/index.html', courts=[])


@main_bp.route('/training')
def training():
    coaches = Coach.query.filter_by(is_active=True).order_by(Coach.id.asc()).all()
    return render_template('main/index.html', courts=[], coaches=coaches)


@main_bp.route('/set-language/<lang>')
def set_language(lang):
    if lang in SUPPORTED_LANGUAGES:
        session['lang'] = lang
    target = request.referrer
    if not target or not target.startswith(request.host_url):
        target = url_for('main.index')
    return redirect(target)


@main_bp.route('/training/request', methods=['POST'])
@rate_limit(limit=5, per_seconds=600, scope='training_request')
def submit_training_request():
    coach_id = request.form.get('coach_id')
    package_name = (request.form.get('package_name') or '').strip()
    package_price = request.form.get('package_price') or 0
    package_sessions = request.form.get('package_sessions') or 0
    full_name = (request.form.get('full_name') or '').strip()[:120]
    phone = (request.form.get('phone') or '').strip()[:50]
    level = (request.form.get('level') or '').strip()[:50]
    note = (request.form.get('note') or '').strip()[:2000]

    if not coach_id or not full_name or not phone or not package_name:
        flash('Please fill in all required fields.', 'warning')
        return redirect(url_for('main.training'))

    try:
        coach = db.session.get(Coach, int(coach_id))
        if not coach or not coach.is_active:
            flash('Please choose a coach.', 'warning')
            return redirect(url_for('main.training'))
        training_request = CoachTrainingRequest(
            coach_id=coach.id, full_name=full_name, phone=phone,
            level=level or None, note=note or None, package_name=package_name[:100],
            package_price=int(package_price or 0), package_sessions=int(package_sessions or 0),
        )
        db.session.add(training_request)
        db.session.commit()
        try:
            from app.services.notify import notify_admins
            notify_admins(title='New training request', message=f'{full_name} · {coach.name}',
                          url='/admin/training-requests', ntype='training_request')
        except Exception:
            pass
        flash('Thank you — our team will contact you shortly.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Training request error: %s', e)
        flash('Something went wrong. Please try again.', 'danger')

    return redirect(url_for('main.training'))


# ---------------------------------------------------------------------------
# PWA plumbing: the service worker must be served from the root to control "/".
# ---------------------------------------------------------------------------
@main_bp.route('/sw.js')
def service_worker():
    resp = make_response(send_from_directory(os.path.join(current_app.root_path, 'static'), 'sw.js',
                                             mimetype='application/javascript'))
    resp.headers['Cache-Control'] = 'no-cache'
    resp.headers['Service-Worker-Allowed'] = '/'
    return resp


@main_bp.route('/offline')
def offline():
    """Shown by the service worker when a page cannot be loaded (no network)."""
    resp = make_response(render_template('offline.html'))
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@main_bp.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(current_app.root_path, 'static'), 'favicon.ico')


@main_bp.route('/robots.txt')
def robots():
    body = 'User-agent: *\nDisallow: /admin/\nDisallow: /pos/\nDisallow: /auth/\nDisallow: /waitlist/\nDisallow: /card/\n'
    return current_app.response_class(body, mimetype='text/plain')
