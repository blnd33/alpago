"""The member's private card page (/card/<token>): card, balance, stamps, offers,
online booking paid with credit, and the card's own home-screen manifest."""
from datetime import date, datetime, timedelta

from flask import render_template, request, jsonify, abort, url_for, current_app, redirect, Response

from app import db
from app.models.booking import Booking
from app.models.membership import Member
from app.models.settings import Settings
from app.models.stadium import Stadium
from app.routes.public_ops import public_bp
from app.services import membership_service as ms
from app.services import wallet
from app.services.card_design import card_svg, qr_svg, barcode_svg
from app.utils.hours import venue_hours
from app.utils.rate_limit import rate_limit
from app.utils.formatting import format_clock


def _member(token):
    m = Member.query.filter_by(token=token).first()
    if not m:
        abort(404)
    return m


def _venue_whatsapp():
    s = Settings.query.first()
    phone = ''.join(ch for ch in ((s.whatsapp or s.phone) if s else '') or '' if ch.isdigit())
    if phone.startswith('00'):
        phone = phone[2:]
    elif phone.startswith('0'):
        phone = '964' + phone[1:]
    return f'https://wa.me/{phone}' if phone else None


@public_bp.route('/card/<token>')
def card(token):
    m = _member(token)
    ms.grant_monthly_perks(m)
    s = Settings.query.first() or Settings()
    today = date.today()
    upcoming = [b for b in Booking.query.filter(Booking.member_id == m.id, Booking.status.in_(('confirmed', 'pending')),
                                                Booking.date >= today - timedelta(days=1))
                .order_by(Booking.date, Booking.start_time).all() if b.display_date >= today]
    courts = Stadium.query.filter_by(is_active=True, show_in_booking=True).order_by(Stadium.sort_order, Stadium.id).all()
    resp = current_app.make_response(render_template(
        'public/card.html', m=m, art=card_svg(m, site_name=(s.site_name or 'Alpago'), show_balance=True, uid='mc'),
        qr=qr_svg(m.card_number), barcode=barcode_svg(m.card_number), court=ms.court_progress(m),
        lounge=ms.lounge_progress(m), rewards=m.available_rewards('court_hour'), offers=ms.running_offers(m),
        upcoming=upcoming, activity=m.transactions.limit(15).all(), courts=courts, hours=venue_hours(s),
        today=today, online=bool(s.member_online_booking), venue_wa=_venue_whatsapp(), rank=ms.rank_info(m),
        last_day=ms.last_book_day(m, today), perks=ms.plan_perks(m.plan),
        apple_wallet=wallet.apple_configured(), google_wallet=wallet.google_configured(),
        phone_tap=wallet.apple_tap_on() or wallet.google_tap_on(),
        days_left=m.days_left(today), remind_days=ms.card_remind_window()))
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


@public_bp.route('/card/<token>/manifest.webmanifest')
def card_manifest(token):
    m = _member(token)
    s = Settings.query.first()
    site = (s.site_name if s else None) or 'Alpago'
    url = url_for('public.card', token=token)
    return jsonify({
        'name': f'{site} Card', 'short_name': f'{site} Card', 'id': url, 'start_url': url, 'scope': url,
        'display': 'standalone', 'orientation': 'portrait', 'background_color': '#F7F3EC', 'theme_color': '#3A2E25',
        'description': f'{m.first_name} · {m.card_number}',
        'icons': [{'src': '/static/icons/icon-192.png', 'sizes': '192x192', 'type': 'image/png'},
                  {'src': '/static/icons/icon-512.png', 'sizes': '512x512', 'type': 'image/png'},
                  {'src': '/static/icons/icon-maskable-512.png', 'sizes': '512x512', 'type': 'image/png',
                   'purpose': 'maskable'}],
    })


def _book_args():
    d = request.get_json(silent=True) or {}
    try:
        day = datetime.strptime(d.get('date', ''), '%Y-%m-%d').date()
    except ValueError:
        day = None
    stadium = db.session.get(Stadium, int(d['stadium_id'])) if str(d.get('stadium_id', '')).isdigit() else None
    return d, day, stadium


@public_bp.route('/card/<token>/pin/<key>', methods=['GET', 'POST'])
@rate_limit(limit=10, per_seconds=600, scope='card_pin_reset')
def card_pin_reset(token, key):
    """The member opens the one-time link the club sent to their phone and picks a new PIN."""
    m = _member(token)
    error, done = None, False
    if request.method == 'POST':
        try:
            ms.use_pin_reset(m, key, request.form.get('pin'), request.form.get('pin_again'))
            done = True
        except ms.CardError as exc:
            from flask import session
            db.session.rollback()
            error = ms._txt(str(exc), session.get('lang', 'en'))
    ok = done or ms.pin_reset_ok(m, key)
    resp = current_app.make_response(render_template('public/card_pin.html', m=m, key=key, ok=ok, done=done,
                                                     error=error, venue_wa=_venue_whatsapp()))
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


@public_bp.route('/card/<token>/push', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='card_push')
def card_push_subscribe(token):
    """The card holder asks this device to be reminded before the card expires."""
    from flask import session
    from app.models.customer_push_subscription import CustomerPushSubscription
    m = _member(token)
    if not m.can_use or not m.expires_on:
        return jsonify({'success': False, 'message': 'This card has no end date to remind you about.'}), 400
    data = request.get_json(silent=True) or {}
    endpoint, p256dh, auth = data.get('endpoint'), data.get('p256dh'), data.get('auth')
    if not (endpoint and p256dh and auth) or len(endpoint) > 1000 or not endpoint.startswith('https://'):
        return jsonify({'success': False, 'message': 'Missing subscription'}), 400
    lang = session.get('lang', 'en')
    sub = CustomerPushSubscription.query.filter_by(endpoint=endpoint).first()
    if sub:
        sub.p256dh, sub.auth, sub.member_id, sub.lang = p256dh, auth, m.id, lang
    else:
        db.session.add(CustomerPushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth, member_id=m.id,
                                                lang=lang, customer_name=m.name))
    db.session.commit()
    return jsonify({'success': True, 'message': ms._txt('card_remind_on', lang)})


@public_bp.route('/card/<token>/quote', methods=['POST'])
def card_quote(token):
    m = _member(token)
    d, day, stadium = _book_args()
    if not stadium or d.get('start_hour') in (None, ''):
        return jsonify({'success': False, 'message': 'Choose a court and a time.'}), 400
    q = ms.booking_quote(m, stadium, int(d['start_hour']), max(1, min(4, int(d.get('hours') or 1))),
                         use_free_hour=bool(d.get('use_free_hour')))
    q['balance'] = int(m.balance or 0)
    q['enough'] = q['total'] <= (m.balance or 0)
    return jsonify({'success': True, **q})


@public_bp.route('/card/<token>/book', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='card_book')
def card_book(token):
    m = _member(token)
    d, day, stadium = _book_args()
    if not day or d.get('start_hour') in (None, ''):
        return jsonify({'success': False, 'message': 'Choose a day and a time.'}), 400
    try:
        booking = ms.book_with_card(m, stadium, day, int(d['start_hour']), d.get('hours') or 1, pin=d.get('pin'),
                                    use_free_hour=bool(d.get('use_free_hour')), notes=(d.get('notes') or '')[:300])
    except ms.CardError as exc:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(exc)}), 400
    return jsonify({'success': True, 'booking_code': booking.code, 'paid': int(booking.final_price or 0),
                    'balance': int(m.balance or 0),
                    'message': f'Booked: {booking.stadium.name}, {booking.display_date:%a %d %b} '
                               f'{format_clock(booking.start_time)}. Code {booking.code}.'}), 201


# ---------------------------------------------------------------------------
# Add the card to Apple Wallet / Google Wallet (only when set up in .env; see docs/wallet-setup.md)
# ---------------------------------------------------------------------------
def _site_name():
    s = Settings.query.first()
    return (s.site_name if s else None) or 'Alpago'


@public_bp.route('/card/<token>/wallet/apple')
@rate_limit(limit=20, per_seconds=600, scope='wallet_pass')
def card_wallet_apple(token):
    if not wallet.apple_configured():
        abort(404)
    m = _member(token)
    data = wallet.apple_pass(m, _site_name(), url_for('public.card', token=m.token, _external=True))
    return Response(data, mimetype='application/vnd.apple.pkpass', headers={
        'Content-Disposition': f'attachment; filename="{m.card_number}.pkpass"', 'Cache-Control': 'no-store'})


@public_bp.route('/card/<token>/wallet/google')
@rate_limit(limit=20, per_seconds=600, scope='wallet_pass')
def card_wallet_google(token):
    if not wallet.google_configured():
        abort(404)
    m = _member(token)
    return redirect(wallet.google_save_url(
        m, _site_name(), url_for('public.card', token=m.token, _external=True), request.host_url.rstrip('/'),
        logo_url=url_for('public.wallet_logo', _external=True)))


@public_bp.route('/wallet-logo.png')
def wallet_logo():
    resp = Response(wallet.logo_png(330, letter=_site_name()[:1].upper()), mimetype='image/png')
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp
