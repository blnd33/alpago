"""Admin: members and their cards, card types, member offers.

Registers on the admin blueprint (endpoints admin.member*, admin.card_type*, admin.offer*),
gated by the Members module and the "Members & cards" permission.
"""
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import render_template, request, redirect, url_for, flash, abort, jsonify, session
from flask_login import login_required, current_user
from sqlalchemy import func, or_

from app import db
from app.models.membership import Member, MembershipPlan, CardTransaction, MemberOffer, LoyaltyReward, CARD_STYLES
from app.models.settings import Settings
from app.routes.admin import admin_bp
from app.services import membership_service as ms
from app.services import site_extras
from app.services.activity_service import log_activity
from app.services.card_design import card_svg, qr_svg, STYLE_NAMES
from app.utils.permissions import permission_required

PERM = 'can_manage_members'


def _int(v, default=None, lo=None, hi=None):
    try:
        x = int(float(str(v).replace(',', '').strip()))
    except (TypeError, ValueError):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _day(v):
    try:
        return datetime.strptime((v or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _log(action, mid, title, note='', amount=None, method='system'):
    try:
        log_activity(action=action, entity_type='member', entity_id=mid, title=title, note=note,
                     amount=int(amount) if amount else None, payment_method=method)
    except Exception as exc:
        print('Activity log error:', exc)


def _is_manager():
    return bool(getattr(current_user, 'is_admin_role', False))


def _managers_only(m):
    """Changing credit by hand, paying it out, refunding a charge or giving a free hour moves value
    without a sale: managers only. Staff can still sell, top up and renew."""
    flash('Only a manager can do this. Ask a manager to change credit, pay it out, refund or give a free hour.', 'danger')
    return redirect(url_for('admin.member_detail', member_id=m.id))


def _member_or_404(member_id):
    return db.session.get(Member, member_id) or abort(404)


def _plans(active_only=False):
    q = MembershipPlan.query
    if active_only:
        q = q.filter_by(is_active=True)
    return q.order_by(MembershipPlan.min_deposit, MembershipPlan.sort_order, MembershipPlan.id).all()


def card_link(m):
    return url_for('public.card', token=m.token, _external=True)


def _wa_number(raw):
    phone = ''.join(ch for ch in (raw or '') if ch.isdigit())
    if phone.startswith('00'):
        phone = phone[2:]
    elif phone.startswith('0'):
        phone = '964' + phone[1:]
    return phone


def whatsapp_link(m):
    phone = _wa_number(m.phone)
    s = Settings.query.first()
    site = (s.site_name if s else None) or 'Alpago'
    msg = (f'{site}: welcome, {m.first_name}! This is your membership card {m.card_number}. '
           f'Open it to see your credit, stamps and member offers, and to book a court: {card_link(m)} '
           f'Keep this link private.')
    return f'https://wa.me/{phone}?text={quote(msg)}' if phone else None


# ===========================================================================
# Members
# ===========================================================================
@admin_bp.route('/members')
@login_required
@permission_required(PERM)
def members():
    q = (request.args.get('q') or '').strip()
    status = request.args.get('status', 'all')
    query = Member.query
    if q:
        like = f'%{q}%'
        query = query.filter(or_(Member.name.ilike(like), Member.phone.ilike(like), Member.card_number.ilike(like)))
    rows = query.order_by(Member.joined_at.desc()).all()
    today = site_extras.now().date()
    expiring_ids = [m.id for m in ms.expiring_cards(today=today)]
    if status in ('active', 'frozen', 'expired'):
        rows = [m for m in rows if m.display_status == status]
    elif status == 'expiring':
        rows = sorted((m for m in rows if m.id in expiring_ids), key=lambda m: (m.expires_on, m.id))
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)   # created_at is local time
    month = CardTransaction.query.filter(CardTransaction.created_at >= month_start)
    stats = {
        'members': Member.query.count(),
        'active': sum(1 for m in Member.query.all() if m.display_status == 'active'),
        'credit': db.session.query(func.coalesce(func.sum(Member.balance), 0)).scalar() or 0,
        'money_month': sum(t.money_in or 0 for t in month.all()),
        'cards_month': month.filter(CardTransaction.kind == 'purchase').count(),
    }
    return render_template('admin/members.html', members=rows, q=q, status=status, stats=stats,
                           plans=_plans(active_only=True), today=today, expiring_count=len(expiring_ids),
                           remind_days=ms.card_remind_window())


@admin_bp.route('/members', methods=['POST'])
@login_required
@permission_required(PERM)
def member_create():
    f = request.form
    name, phone = (f.get('name') or '').strip(), (f.get('phone') or '').strip()
    if not name or len(ms.phone_key(phone)) < 7:
        flash('Enter the member\'s name and phone number.', 'warning')
        return redirect(url_for('admin.members'))
    existing = ms.find_member(phone)
    if existing and f.get('confirm_duplicate') != '1':
        flash(f'{existing.name} already has a card with this phone number ({existing.card_number}).', 'warning')
        return redirect(url_for('admin.member_detail', member_id=existing.id))
    plan = db.session.get(MembershipPlan, _int(f.get('plan_id'), 0)) or ms.default_plan()
    pin = (f.get('pin') or '').strip()
    if pin and (not pin.isdigit() or not 4 <= len(pin) <= 6):
        flash('The PIN must be 4 to 6 digits.', 'warning')
        return redirect(url_for('admin.members'))
    try:
        m = ms.sell_card(name, phone, plan=plan, paid_method=f.get('paid_method') or 'cash',
                         topup=_int(f.get('topup'), 0, 0), topup_method=f.get('topup_method') or 'cash', pin=pin or None,
                         email=(f.get('email') or '').strip() or None, birthday=_day(f.get('birthday')),
                         notes=(f.get('notes') or '').strip() or None, user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.members'))
    _log('sell_card', m.id, 'Sold membership card', f'{m.name} | {m.card_number} | {plan.name}', plan.price,
         f.get('paid_method') or 'cash')
    flash(f'Card {m.card_number} created for {m.name}. Send them their card link.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id, new=1))


@admin_bp.route('/members/<int:member_id>')
@login_required
@permission_required(PERM)
def member_detail(member_id):
    from app.models.booking import Booking
    from app.models.pos_session import POSSession
    m = _member_or_404(member_id)
    ms.grant_monthly_perks(m)
    s = Settings.query.first() or Settings()
    bonus_pct, bonus_offer = ms.topup_bonus(m)
    return render_template(
        'admin/member_detail.html', m=m, art=card_svg(m, site_name=s.site_name or 'Alpago', show_balance=True, uid='ad'),
        qr=qr_svg(m.card_number, scale=4), link=card_link(m), wa=whatsapp_link(m),
        ledger=m.transactions.limit(100).all(), rewards=m.rewards.order_by(LoyaltyReward.id.desc()).limit(20).all(),
        bookings=Booking.query.filter_by(member_id=m.id).order_by(Booking.date.desc(), Booking.start_time.desc()).limit(20).all(),
        sessions=POSSession.query.filter_by(member_id=m.id).order_by(POSSession.id.desc()).limit(20).all(),
        court=ms.court_progress(m), lounge=ms.lounge_progress(m), plans=_plans(), offers=ms.running_offers(m),
        court_pct=ms.court_discount(m)[0], lounge_pct=ms.lounge_discount(m)[0], bonus_pct=bonus_pct,
        bonus_offer=bonus_offer, is_new=request.args.get('new') == '1', rank=ms.rank_info(m), is_manager=_is_manager(),
        receipt_kinds=ms.RECEIPT_KINDS,
        refundable={tx.id: ms.refundable(tx) for tx in m.transactions.filter_by(kind='spend').limit(100)})


@admin_bp.route('/members/<int:member_id>/receipt/<int:tx_id>')
@login_required
def member_receipt(member_id, tx_id):
    """An 80mm till receipt for a card sale, top-up, renewal, pay-out or replacement.
    Open to card staff and to the till (POS users sell and top up cards there)."""
    if not (current_user.has_perm(PERM) or current_user.has_perm('can_use_pos')):
        abort(403)
    m = _member_or_404(member_id)
    tx = db.session.get(CardTransaction, tx_id)
    if not tx or tx.member_id != m.id:
        abort(404)
    rows = ms.receipt_rows(tx)
    if rows is None:
        abort(404)
    back = request.args.get('back') or ''
    if back == 'pos':
        back_url = url_for('pos.cards', id=m.id)
    elif back.startswith('session-') and back[8:].isdigit():
        back_url = url_for('pos.session_detail', session_id=int(back[8:]))
    else:
        back_url = url_for('admin.member_detail', member_id=m.id) if current_user.has_perm(PERM) else url_for('pos.cards', id=m.id)
    return render_template('admin/card_receipt.html', m=m, tx=tx, rows=rows, settings=Settings.query.first(),
                           paid=sum(r.money_in or 0 for r in rows), back_url=back_url)


@admin_bp.route('/members/<int:member_id>/remind', methods=['POST'])
@login_required
@permission_required(PERM)
def member_remind(member_id):
    """Open WhatsApp to the member with a reminder that the card expires soon, and note it was sent."""
    m = _member_or_404(member_id)
    url = ms.card_whatsapp_reminder_url(m, session.get('lang', 'en'), card_link(m)) if m.can_use else None
    if not url:
        flash('This card has no phone to message, no end date, or cannot be used.', 'warning')
        return redirect(request.referrer or url_for('admin.member_detail', member_id=m.id))
    m.reminded_at = datetime.now()
    db.session.commit()
    _log('card_reminded', m.id, 'Member reminded on WhatsApp that the card expires soon', f'{m.name} | {m.card_number}')
    return redirect(url)


@admin_bp.route('/members/<int:member_id>/topup', methods=['POST'])
@login_required
@permission_required(PERM)
def member_topup(member_id):
    m = _member_or_404(member_id)
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    try:
        added, bonus = ms.top_up(m, _int(request.form.get('amount'), 0), method, user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('card_topup', m.id, 'Card top-up', f'{m.name} | {m.card_number} | +{added - bonus:,.0f}'
             + (f' (+{bonus:,} bonus)' if bonus else ''), added - bonus, method)
        flash(f'{added:,.0f} IQD added' + (f', including a {bonus:,} IQD bonus' if bonus else '')
              + f'. New balance: {m.balance:,.0f} IQD.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/adjust', methods=['POST'])
@login_required
@permission_required(PERM)
def member_adjust(member_id):
    m = _member_or_404(member_id)
    if not _is_manager():
        return _managers_only(m)
    try:
        ms.adjust(m, _int(request.form.get('amount'), 0), request.form.get('note'), user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('card_adjust', m.id, 'Card credit corrected', f'{m.name} | {request.form.get("amount")} | {request.form.get("note")}')
        flash(f'Balance corrected. New balance: {m.balance:,.0f} IQD.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/renew', methods=['POST'])
@login_required
@permission_required(PERM)
def member_renew(member_id):
    m = _member_or_404(member_id)
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    ms.renew(m, method, user_id=current_user.id)
    _log('card_renew', m.id, 'Renewed membership card', f'{m.name} | {m.card_number}',
         m.plan.price if m.plan else 0, method)
    flash('Card renewed' + (f' until {m.expires_on:%d %b %Y}.' if m.expires_on else '.'), 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/status', methods=['POST'])
@login_required
@permission_required(PERM)
def member_status(member_id):
    m = _member_or_404(member_id)
    m.status = 'frozen' if request.form.get('status') == 'frozen' else 'active'
    if m.status == 'active':
        ms.apply_rank(m, user_id=current_user.id)   # top-ups made it earn a higher card while it was off
    db.session.commit()
    _log('card_status', m.id, f'Card {m.status}', f'{m.name} | {m.card_number}')
    flash('Card deactivated: it cannot be used until you activate it again.' if m.status == 'frozen' else 'Card is active again.',
          'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/link', methods=['POST'])
@login_required
@permission_required(PERM)
def member_rotate_link(member_id):
    m = _member_or_404(member_id)
    m.rotate_token()
    db.session.commit()
    _log('card_new_link', m.id, 'New card link', f'{m.name} | {m.card_number}')
    flash('New card link made. The old link no longer works: send the new one to the member.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/replace', methods=['POST'])
@login_required
@permission_required(PERM)
def member_replace(member_id):
    """A lost or broken card: new number and link, same member, balance and rewards."""
    m = _member_or_404(member_id)
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    try:
        old = ms.replace_card(m, request.form.get('reason'), _int(request.form.get('fee'), 0, 0), method,
                              user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.member_detail', member_id=m.id))
    tx = ms.last_receipt(m, ('replaced',))
    _log('card_replaced', m.id, 'Card replaced (lost)', f'{m.name} | {old} -> {m.card_number} | {request.form.get("reason")}',
         tx.money_in or None, method if tx.money_in else 'system')
    flash(f'New card {m.card_number} for {m.name}. The old card {old}, its link and NFC tag no longer work. '
          'Send the member the new card link.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/pin-link', methods=['POST'])
@login_required
@permission_required(PERM)
def member_pin_link(member_id):
    """Forgotten PIN: send a one-time link to the member's own phone, where they choose a new PIN."""
    m = _member_or_404(member_id)
    raw = ms.make_pin_reset(m)
    link = url_for('public.card_pin_reset', token=m.token, key=raw, _external=True)
    url = ms.pin_reset_whatsapp_url(m, link, session.get('lang', 'en'))
    _log('card_pin_link', m.id, 'PIN reset link sent to the member', f'{m.name} | {m.card_number}')
    if not url:
        flash('This member has no phone number to send the link to. Set the PIN here with them instead.', 'warning')
        return redirect(url_for('admin.member_detail', member_id=m.id))
    return redirect(url)


@admin_bp.route('/members/<int:member_id>/pin', methods=['POST'])
@login_required
@permission_required(PERM)
def member_pin(member_id):
    m = _member_or_404(member_id)
    pin = (request.form.get('pin') or '').strip()
    if request.form.get('action') == 'clear':
        m.set_pin(None)
        flash('PIN removed.', 'success')
    elif pin.isdigit() and 4 <= len(pin) <= 6:
        m.set_pin(pin)
        flash('PIN saved. It is now needed to pay with this card.', 'success')
    else:
        flash('The PIN must be 4 to 6 digits.', 'warning')
        return redirect(url_for('admin.member_detail', member_id=m.id))
    db.session.commit()
    _log('card_pin', m.id, 'Card PIN changed', f'{m.name} | {m.card_number}')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/edit', methods=['POST'])
@login_required
@permission_required(PERM)
def member_update(member_id):
    m = _member_or_404(member_id)
    f = request.form
    name, phone = (f.get('name') or '').strip(), (f.get('phone') or '').strip()
    if not name or len(ms.phone_key(phone)) < 7:
        flash('Name and phone are required.', 'warning')
        return redirect(url_for('admin.member_detail', member_id=m.id))
    m.name, m.phone = name[:100], phone[:20]
    m.email = (f.get('email') or '').strip()[:120] or None
    m.birthday = _day(f.get('birthday'))
    m.notes = (f.get('notes') or '').strip() or None
    plan = db.session.get(MembershipPlan, _int(f.get('plan_id'), 0))
    if plan:
        m.plan_id = plan.id
    if 'expires_on' in f:
        m.expires_on = _day(f.get('expires_on'))
    if f.get('new_design') == '1':
        import secrets
        m.design_seed = secrets.randbelow(2 ** 31)
    db.session.commit()
    flash('Member saved.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/reward', methods=['POST'])
@login_required
@permission_required(PERM)
def member_reward(member_id):
    """Give a free court hour by hand (goodwill), or cancel an unused one."""
    m = _member_or_404(member_id)
    if request.form.get('action') == 'revoke':
        r = db.session.get(LoyaltyReward, _int(request.form.get('reward_id'), 0))
        if r and r.member_id == m.id and r.status == 'available':
            r.status = 'revoked'
            db.session.commit()
            flash('Free hour cancelled.', 'success')
    elif not _is_manager():
        return _managers_only(m)
    else:
        db.session.add(LoyaltyReward(member_id=m.id, kind='court_hour', note=f'Given by {current_user.username}'))
        db.session.commit()
        _log('card_reward', m.id, 'Gave a free court hour', f'{m.name} | {m.card_number}')
        flash('Free court hour added to the card.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/card.svg')
@login_required
@permission_required(PERM)
def member_card_svg(member_id):
    m = _member_or_404(member_id)
    s = Settings.query.first()
    svg = card_svg(m, site_name=(s.site_name if s else None) or 'Alpago', uid='dl')
    return current_app_response(svg, f'{m.card_number}.svg')


def current_app_response(svg, filename):
    from flask import current_app
    resp = current_app.response_class(svg, mimetype='image/svg+xml')
    resp.headers['Content-Disposition'] = f'attachment; filename="{filename}"'
    return resp


@admin_bp.route('/members/api/lookup')
@login_required
def member_lookup():
    """Find a card by code, phone or name (POS and admin search)."""
    if not (current_user.has_perm(PERM) or current_user.has_perm('can_use_pos')):
        return jsonify({'success': False, 'message': 'No access'}), 403
    q = (request.args.get('q') or '').strip()
    m = ms.find_member(q)
    if not m:
        return jsonify({'success': False, 'message': 'No card found.'}), 404
    return jsonify({'success': True, 'member': _member_json(m)})


def _member_json(m):
    rewards = len(m.available_rewards('court_hour'))
    return {'id': m.id, 'name': m.name, 'phone': m.phone, 'card_number': m.card_number,
            'balance': int(m.balance or 0), 'status': m.display_status, 'has_pin': m.has_pin,
            'plan': m.plan.name if m.plan else None, 'free_hours': rewards,
            'court_pct': ms.court_discount(m)[0], 'lounge_pct': ms.lounge_discount(m)[0]}


# ===========================================================================
# Card types
# ===========================================================================
@admin_bp.route('/card-types')
@login_required
@permission_required(PERM)
def card_types():
    import types
    plans = _plans()
    previews = {}
    for p in plans:
        sample = types.SimpleNamespace(id=p.id, name='Member Name', card_number='ALP-M-XXXXXX', design_seed=4242 + p.id,
                                       style=p.style, joined_at=datetime.utcnow(), balance=0, plan=p)
        previews[p.id] = card_svg(sample, uid=f'p{p.id}')
    return render_template('admin/card_types.html', plans=plans, previews=previews, styles=CARD_STYLES,
                           style_names=STYLE_NAMES)


@admin_bp.route('/card-types', methods=['POST'])
@login_required
@permission_required(PERM)
def card_type_save():
    f = request.form
    plan = db.session.get(MembershipPlan, _int(f.get('id'), 0)) or MembershipPlan()
    plan.name = (f.get('name') or '').strip()[:80]
    if not plan.name:
        flash('Give the card type a name.', 'warning')
        return redirect(url_for('admin.card_types'))
    plan.description = (f.get('description') or '').strip()[:300] or None
    plan.price = _int(f.get('price'), 0, 0)
    plan.validity_days = _int(f.get('validity_days'), 0, 0) or None
    plan.included_credit = _int(f.get('included_credit'), 0, 0)
    plan.court_discount = _int(f.get('court_discount'), 0, 0, 100)
    plan.lounge_discount = _int(f.get('lounge_discount'), 0, 0, 100)
    plan.style = f.get('style') if f.get('style') in CARD_STYLES else 'espresso'
    plan.sort_order = _int(f.get('sort_order'), 0, 0)
    plan.min_deposit = _int(f.get('min_deposit'), 0, 0)
    plan.book_ahead_days = _int(f.get('book_ahead_days'), 0, 0, 90)
    plan.monthly_free_hours = _int(f.get('monthly_free_hours'), 0, 0, 10)
    plan.monthly_credit = _int(f.get('monthly_credit'), 0, 0)
    plan.perks = '\n'.join(ln.strip() for ln in (f.get('perks') or '').splitlines() if ln.strip())[:1000] or None
    plan.is_active = f.get('is_active') in ('on', '1', 'true')
    if not plan.id:
        db.session.add(plan)
    db.session.commit()
    moved = ms.apply_rank_all(user_id=current_user.id)
    flash(f'Card type "{plan.name}" saved.' + (f' {moved} member(s) moved up to a higher card.' if moved else ''), 'success')
    return redirect(url_for('admin.card_types'))


# ===========================================================================
# Offers
# ===========================================================================
@admin_bp.route('/member-offers')
@login_required
@permission_required(PERM)
def offers():
    rows = MemberOffer.query.order_by(MemberOffer.is_active.desc(), MemberOffer.id.desc()).all()
    return render_template('admin/member_offers.html', offers=rows, plans=_plans(), kinds=MemberOffer.KINDS,
                           today=date.today())


@admin_bp.route('/member-offers', methods=['POST'])
@login_required
@permission_required(PERM)
def offer_save():
    f = request.form
    o = db.session.get(MemberOffer, _int(f.get('id'), 0)) or MemberOffer()
    o.title = (f.get('title') or '').strip()[:120]
    if not o.title:
        flash('Give the offer a title.', 'warning')
        return redirect(url_for('admin.offers'))
    o.description = (f.get('description') or '').strip()[:500] or None
    o.kind = f.get('kind') if f.get('kind') in MemberOffer.KINDS else 'announcement'
    o.value = _int(f.get('value'), 0, 0, 100) if o.kind != 'announcement' else 0
    o.plan_id = _int(f.get('plan_id'), 0) or None
    o.starts_on, o.ends_on = _day(f.get('starts_on')), _day(f.get('ends_on'))
    if o.starts_on and o.ends_on and o.ends_on < o.starts_on:
        flash('The offer must end after it starts.', 'warning')
        return redirect(url_for('admin.offers'))
    o.is_active = f.get('is_active') in ('on', '1', 'true')
    if not o.id:
        db.session.add(o)
    db.session.commit()
    flash(f'Offer "{o.title}" saved.' + ('' if o.is_running else ' It is not running right now (check the dates or switch).'),
          'success')
    return redirect(url_for('admin.offers'))


@admin_bp.route('/member-offers/<int:offer_id>/delete', methods=['POST'])
@login_required
@permission_required(PERM)
def offer_delete(offer_id):
    o = db.session.get(MemberOffer, offer_id) or abort(404)
    db.session.delete(o)
    db.session.commit()
    flash('Offer deleted.', 'success')
    return redirect(url_for('admin.offers'))


# ---------------------------------------------------------------------------
# Card requests from the website: accept (creates and activates the card) or decline
# ---------------------------------------------------------------------------
def _request_or_404(req_id):
    from app.models.membership import CardRequest
    return db.session.get(CardRequest, req_id) or abort(404)


@admin_bp.route('/members/requests')
@login_required
@permission_required(PERM)
def card_requests():
    from app.models.membership import CardRequest
    status = request.args.get('status', 'pending')
    if status not in CardRequest.STATUSES:
        status = 'pending'
    rows = CardRequest.query.filter_by(status=status).order_by(CardRequest.created_at.desc()).limit(300).all()
    counts = dict(db.session.query(CardRequest.status, func.count(CardRequest.id)).group_by(CardRequest.status).all())
    # who already has a card with the same phone number, so staff don't make a second one
    existing = {}
    if status == 'pending':
        for r in rows:
            m = ms.find_member(r.phone)
            if m:
                existing[r.id] = m
    wa = {r.id: _wa_number(r.phone) for r in rows}
    return render_template('admin/card_requests.html', rows=rows, status=status, counts=counts, existing=existing, wa=wa,
                           plans=_plans(active_only=True), start_plan=ms.default_plan())


@admin_bp.route('/members/requests/<int:req_id>/accept', methods=['POST'])
@login_required
@permission_required(PERM)
def card_request_accept(req_id):
    r = _request_or_404(req_id)
    if r.status != 'pending':
        flash('This request was already handled.', 'warning')
        return redirect(url_for('admin.card_requests'))
    f = request.form
    existing = ms.find_member(r.phone)
    if existing and f.get('confirm_duplicate') != '1':
        flash(f'{existing.name} already has a card with this phone number ({existing.card_number}). '
              f'Use "Link to this card" or accept again to make a second card.', 'warning')
        return redirect(url_for('admin.card_requests'))
    plan = db.session.get(MembershipPlan, _int(f.get('plan_id'), 0)) or ms.default_plan()
    pin = (f.get('pin') or '').strip()
    if pin and (not pin.isdigit() or not 4 <= len(pin) <= 6):
        flash('The PIN must be 4 to 6 digits.', 'warning')
        return redirect(url_for('admin.card_requests'))
    try:
        m = ms.sell_card(r.name, r.phone, plan=plan, paid_method=f.get('paid_method') or 'cash', pin=pin or None,
                         email=r.email, notes=r.note, user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.card_requests'))
    r.status, r.member_id, r.handled_by, r.handled_at = 'accepted', m.id, current_user.id, datetime.now()
    db.session.commit()
    _log('sell_card', m.id, 'Card request accepted', f'{m.name} | {m.card_number} | {plan.name}', plan.price,
         f.get('paid_method') or 'cash')
    flash(f'Card {m.card_number} is active for {m.name}. Send them their card link.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id, new=1))


@admin_bp.route('/members/requests/<int:req_id>/link', methods=['POST'])
@login_required
@permission_required(PERM)
def card_request_link(req_id):
    """The person already has a card: close the request against it instead of making a second card."""
    r = _request_or_404(req_id)
    m = ms.find_member(r.phone)
    if r.status != 'pending' or not m:
        return redirect(url_for('admin.card_requests'))
    r.status, r.member_id, r.handled_by, r.handled_at = 'accepted', m.id, current_user.id, datetime.now()
    db.session.commit()
    flash(f'Request closed: {m.name} already has card {m.card_number}.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/requests/<int:req_id>/decline', methods=['POST'])
@login_required
@permission_required(PERM)
def card_request_decline(req_id):
    r = _request_or_404(req_id)
    if r.status == 'pending':
        r.status, r.handled_by, r.handled_at = 'declined', current_user.id, datetime.now()
        db.session.commit()
        flash(f'Request from {r.name} declined.', 'success')
    return redirect(url_for('admin.card_requests'))


# ---------------------------------------------------------------------------
# Inactive members: a "we miss you" WhatsApp message, one tap each
# ---------------------------------------------------------------------------
@admin_bp.route('/members/inactive')
@login_required
@permission_required(PERM)
def members_inactive():
    s = Settings.query.first() or Settings()
    days = _int(request.args.get('days'), 30, 7, 365)
    show_all = request.args.get('all') == '1'
    rows = ms.inactive_members(days)
    recent = datetime.now() - timedelta(days=14)
    hidden = 0
    if not show_all:
        before = len(rows)
        rows = [r for r in rows if not (r['member'].last_contacted_at and r['member'].last_contacted_at > recent)]
        hidden = before - len(rows)
    site = s.site_name or 'Alpago'
    template = s.winback_message or ms.WINBACK_DEFAULT
    for r in rows:
        m = r['member']
        phone = _wa_number(m.phone)
        r['wa'] = f"https://wa.me/{phone}?text={quote(ms.winback_text(m, template, card_link(m), site))}" if phone else None
    return render_template('admin/members_inactive.html', rows=rows, days=days, show_all=show_all, hidden=hidden,
                           template=template, now=datetime.now())


@admin_bp.route('/members/inactive/message', methods=['POST'])
@login_required
@permission_required(PERM)
def members_inactive_message():
    s = Settings.query.first()
    text = (request.form.get('winback_message') or '').strip()[:1000]
    if s:
        s.winback_message = text if text and text != ms.WINBACK_DEFAULT else None
        db.session.commit()
    flash('Message saved.', 'success')
    return redirect(url_for('admin.members_inactive', days=request.form.get('days') or None))


@admin_bp.route('/members/<int:member_id>/contacted', methods=['POST'])
@login_required
@permission_required(PERM)
def member_contacted(member_id):
    m = _member_or_404(member_id)
    m.last_contacted_at = datetime.now()
    db.session.commit()
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# Refunds and NFC tag on the member page
# ---------------------------------------------------------------------------
@admin_bp.route('/members/<int:member_id>/refund/<int:tx_id>', methods=['POST'])
@login_required
@permission_required(PERM)
def member_refund(member_id, tx_id):
    m = _member_or_404(member_id)
    if not _is_manager():
        return _managers_only(m)
    tx = db.session.get(CardTransaction, tx_id)
    if not tx or tx.member_id != m.id:
        abort(404)
    try:
        row = ms.refund_charge(tx, _int(request.form.get('amount'), 0, 0), request.form.get('reason'), user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('card_refund', m.id, 'Card charge refunded', f'{m.name} | {row.credit_change:,.0f} | {row.note}', row.credit_change)
        flash(f'{row.credit_change:,.0f} IQD refunded to the card. New balance: {m.balance:,.0f} IQD.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/payout', methods=['POST'])
@login_required
@permission_required(PERM)
def member_payout(member_id):
    m = _member_or_404(member_id)
    if not _is_manager():
        return _managers_only(m)
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    try:
        row = ms.pay_out(m, _int(request.form.get('amount'), 0, 0), method, request.form.get('note'), user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('card_payout', m.id, 'Card credit paid back', f'{m.name} | {-row.credit_change:,.0f} | {row.note}',
             -row.credit_change, method)
        flash(f'{-row.credit_change:,.0f} IQD paid back. New balance: {m.balance:,.0f} IQD.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))


@admin_bp.route('/members/<int:member_id>/nfc', methods=['POST'])
@login_required
@permission_required(PERM)
def member_nfc(member_id):
    m = _member_or_404(member_id)
    if request.form.get('remove'):
        m.nfc_uid = None
        db.session.commit()
        flash('NFC tag removed from this card.', 'success')
    else:
        try:
            ms.link_nfc(m, request.form.get('nfc_uid'))
        except ms.CardError as exc:
            db.session.rollback()
            flash(str(exc), 'warning')
        else:
            flash('NFC tag linked. Tapping it now finds this card at the counter.', 'success')
    return redirect(url_for('admin.member_detail', member_id=m.id))
