"""Gift cards on the website (/gift): ask for one, then share its page once it is paid.
Switched on/off in Admin > Website > Extras."""
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort, session, make_response, jsonify

from app.models.gift_card import GiftCard, STYLES
from app.services import gift_service as gs
from app.services import site_extras
from app.utils.rate_limit import rate_limit

gift_bp = Blueprint('gift', __name__)


def _msg(key):
    from app.services import site_content
    from app.translations import get_translation
    lang = session.get('lang', 'en')
    return site_content.text(key, lang) or get_translation(key, lang)


def _on():
    if not site_extras.flag('x_gifts_on'):
        abort(404)


def _private(html):
    resp = make_response(html)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex'
    return resp


@gift_bp.route('/gift')
def gift_new():
    _on()
    return render_template('public/gift.html', amounts=gs.amounts(), styles=STYLES, months=gs.valid_months(),
                           min_amount=gs.MIN_AMOUNT, max_amount=gs.MAX_AMOUNT, form={})


@gift_bp.route('/gift', methods=['POST'])
@rate_limit(limit=5, per_seconds=600, scope='gift_new')
def gift_create():
    _on()
    f = request.form
    if f.get('website'):            # honeypot
        return redirect(url_for('gift.gift_new'))
    amount = f.get('amount_custom') if f.get('amount') == 'other' else f.get('amount')
    try:
        gift = gs.ask(amount, f.get('style'), f.get('to_name'), f.get('from_name'), f.get('message'), f.get('phone'))
    except gs.GiftError as exc:
        flash(_msg(str(exc)), 'error')
        return render_template('public/gift.html', amounts=gs.amounts(), styles=STYLES, months=gs.valid_months(),
                               min_amount=gs.MIN_AMOUNT, max_amount=gs.MAX_AMOUNT, form=f), 400
    return redirect(url_for('gift.gift_page', token=gift.token, new=1))


@gift_bp.route('/gift/<token>')
def gift_page(token):
    _on()
    gift = GiftCard.query.filter_by(token=token).first_or_404()
    share = url_for('gift.gift_page', token=gift.token, _external=True)
    return _private(render_template('public/gift_page.html', gift=gift, share=share, is_new=request.args.get('new') == '1',
                                    today=site_extras.now().date(), remind_days=gs.remind_window()))


@gift_bp.route('/gift/<token>/push', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='gift_push')
def gift_push_subscribe(token):
    """Whoever holds the gift asks this device to be reminded before it expires."""
    _on()
    gift = GiftCard.query.filter_by(token=token).first_or_404()
    if not gift.usable(site_extras.now().date()):
        return jsonify({'success': False, 'message': _msg('ws_gift_remind_not_now')}), 400
    data = request.get_json(silent=True) or {}
    endpoint, p256dh, auth = data.get('endpoint'), data.get('p256dh'), data.get('auth')
    if not (endpoint and p256dh and auth) or len(endpoint) > 1000 or not endpoint.startswith('https://'):
        return jsonify({'success': False, 'message': 'Missing subscription'}), 400
    from app import db
    from app.models.customer_push_subscription import CustomerPushSubscription
    lang = session.get('lang', 'en')
    sub = CustomerPushSubscription.query.filter_by(endpoint=endpoint).first()
    if sub:
        sub.p256dh, sub.auth, sub.gift_card_id, sub.lang = p256dh, auth, gift.id, lang
    else:
        db.session.add(CustomerPushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth, gift_card_id=gift.id,
                                                lang=lang, customer_name=gift.to_name))
    db.session.commit()
    return jsonify({'success': True, 'message': _msg('ws_gift_remind_on')})


@gift_bp.route('/gift/check', methods=['GET', 'POST'])
@rate_limit(limit=12, per_seconds=600, scope='gift_check')
def gift_check():
    _on()
    gift, asked = None, False
    if request.method == 'POST':
        asked = True
        gift = gs.find(request.form.get('code'))
    return _private(render_template('public/gift_check.html', gift=gift, asked=asked, today=site_extras.now().date()))
