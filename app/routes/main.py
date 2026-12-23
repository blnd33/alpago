import os

from flask import (Blueprint, render_template, session, redirect, request, url_for,
                   send_from_directory, current_app, make_response)
from app.models.stadium import Stadium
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
    coaches, coach_cards = [], []
    if current_settings_module('training'):
        from app.services import lesson_service as ls
        coaches = ls.bookable_coaches()
        from app.models.coach import Coach
        coach_cards = Coach.query.filter_by(is_active=True).order_by(Coach.id).all()
    next_tournament = None
    if current_settings_module('tournaments'):
        next_tournament = (Tournament.query.filter(Tournament.status.in_(['open', 'closed', 'live']), Tournament.day >= date.today())
                           .order_by(Tournament.day, Tournament.start_hour).first())
    has_plans = False
    if current_settings_module('members'):
        from app.models.membership import MembershipPlan
        has_plans = MembershipPlan.query.filter_by(is_active=True).first() is not None
    from app.models.settings import Settings
    from app.services import site_extras
    return render_template('main/index.html', courts=_courts(), coaches=coaches, coach_cards=coach_cards, facts=_venue_facts(),
                           next_tournament=next_tournament, has_plans=has_plans,
                           happy=site_extras.happy_hour(Settings.query.first()), wx=site_extras.weather(),
                           live=site_extras.courts_now(Settings.query.first()))


@main_bp.route('/api/live-courts')
def live_courts():
    """The live court line, re-rendered (the home page refreshes it every minute)."""
    from app.models.settings import Settings
    from app.services import site_extras
    resp = make_response(render_template('partials/live_courts.html', live=site_extras.courts_now(Settings.query.first())))
    resp.headers['Cache-Control'] = 'no-store'
    return resp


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
    plans = MembershipPlan.query.filter_by(is_active=True).order_by(MembershipPlan.min_deposit, MembershipPlan.sort_order, MembershipPlan.price).all()
    return render_template('main/membership.html', plans=plans, facts=_venue_facts())


@main_bp.route('/membership/request', methods=['POST'])
@rate_limit(limit=5, per_seconds=600, scope='card_request')
def membership_request():
    """A visitor asks for a membership card; it waits in Admin > Members > Card requests."""
    from flask import flash
    from app import db
    from app.models.membership import CardRequest
    from app.services import membership_service as ms
    from app.services import site_content
    from app.translations import get_translation
    lang = session.get('lang', 'en')

    def msg(key):
        return site_content.text(key, lang) or get_translation(key, lang)

    if not current_app.module_on('members'):
        return redirect(url_for('main.membership'))
    f = request.form
    if f.get('website'):   # honeypot: real visitors never fill this hidden field
        return redirect(url_for('main.membership'))
    name, phone = (f.get('name') or '').strip()[:100], (f.get('phone') or '').strip()[:20]
    if not name or len(ms.phone_key(phone)) < 7:
        flash(msg('ws_req_err'), 'error')
        return redirect(url_for('main.membership') + '#request')
    key = ms.phone_key(phone)
    already = [r for r in CardRequest.query.filter_by(status='pending').all() if ms.phone_key(r.phone) == key]
    if not already:
        req = CardRequest(name=name, phone=phone, email=(f.get('email') or '').strip()[:120] or None,
                          note=(f.get('note') or '').strip()[:500] or None, lang=lang)
        db.session.add(req)
        db.session.commit()
        try:
            from app.services.notify import notify_admins
            notify_admins(title='New card request', message=f'{name} · {phone}', url='/admin/members/requests',
                          ntype='member')
        except Exception as exc:
            current_app.logger.warning('Card request notify failed: %s', exc)
    flash(msg('ws_req_thanks'), 'success')
    return redirect(url_for('main.membership') + '#request')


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
