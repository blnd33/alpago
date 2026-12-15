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
# Public website: home, the club, visit us, membership.
# ---------------------------------------------------------------------------
def _courts():
    return Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()


def _venue_facts():
    """Opening hours, court price and quiet-hours discount, for the site's fact strips."""
    from app.models.settings import Settings
    from app.services.slots import court_price
    s = Settings.query.first()
    courts = _courts()
    prices = sorted({court_price(c, s) for c in courts}) or [court_price(None, s)]
    pct = int((s.discount_percentage or 0) if s else 0)
    return {
        'open': int(s.opening_hour if s and s.opening_hour is not None else 8),
        'close': int(s.closing_hour if s and s.closing_hour is not None else 1),
        'price_from': prices[0],
        'price_to': prices[-1],
        'discount': pct,
        'discount_start': int(s.discount_start_hour if s and s.discount_start_hour is not None else 12),
        'discount_end': int(s.discount_end_hour if s and s.discount_end_hour is not None else 16),
        'courts': len(courts),
    }


@main_bp.route('/')
def index():
    from datetime import date
    from app.models.tournament import Tournament
    coaches = []
    if current_settings_module('training'):
        from app.services import lesson_service as ls
        coaches = ls.bookable_coaches()
    next_tournament = None
    if current_settings_module('tournaments'):
        next_tournament = (Tournament.query.filter(Tournament.status.in_(['open', 'closed', 'live']), Tournament.day >= date.today())
                           .order_by(Tournament.day, Tournament.start_hour).first())
    has_plans = False
    if current_settings_module('members'):
        from app.models.membership import MembershipPlan
        has_plans = MembershipPlan.query.filter_by(is_active=True).first() is not None
    return render_template('main/index.html', courts=_courts(), coaches=coaches, facts=_venue_facts(),
                           next_tournament=next_tournament, has_plans=has_plans)


@main_bp.route('/about')
def about():
    return render_template('main/club.html', courts=_courts(), facts=_venue_facts())


@main_bp.route('/contact')
def contact():
    from datetime import date
    return render_template('main/visit.html', facts=_venue_facts(), today_wd=date.today().weekday())


@main_bp.route('/membership')
def membership():
    from app.models.membership import MembershipPlan
    plans = MembershipPlan.query.filter_by(is_active=True).order_by(MembershipPlan.sort_order, MembershipPlan.price).all()
    return render_template('main/membership.html', plans=plans, facts=_venue_facts())


def current_settings_module(key):
    return current_app.module_on(key)


@main_bp.route('/training')
def training():
    # Coaches and online lesson booking live on the public lessons page.
    return redirect(url_for('public.coach_lessons'), code=302)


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
    from markupsafe import Markup
    from app.utils.brand import logo_svg
    logo = Markup(logo_svg('currentColor').replace('<svg ', '<svg class="mark" role="img" aria-label="Alpago" ', 1))
    resp = make_response(render_template('offline.html', logo=logo))
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@main_bp.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(current_app.root_path, 'static'), 'favicon.ico')


@main_bp.route('/robots.txt')
def robots():
    body = 'User-agent: *\nDisallow: /admin/\nDisallow: /pos/\nDisallow: /auth/\nDisallow: /waitlist/\nDisallow: /card/\n'
    return current_app.response_class(body, mimetype='text/plain')
