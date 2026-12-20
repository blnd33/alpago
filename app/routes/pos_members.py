"""POS: membership cards at the counter.

Registers on the POS blueprint (endpoints pos.member_* and pos.card*, gated by the
Members module like the admin pages). Any user with POS access can attach a card
to a bill, sell a card and top one up; editing cards stays in the admin panel.
"""
from datetime import datetime

from flask import render_template, request, redirect, url_for, flash, jsonify
from flask_login import current_user

from app import db
from app.models.membership import Member, MembershipPlan, CardTransaction
from app.models.pos_session import POSSession
from app.models.settings import Settings
from app.routes.pos import pos_bp, compute_play_time_and_price
from app.services import membership_service as ms
from app.services.activity_service import log_activity


def _wants_json():
    return request.is_json or request.headers.get('X-Requested-With') == 'fetch' or \
        'application/json' in (request.headers.get('Accept') or '')


def _reply(ok, message, session_id=None, status=200, **extra):
    if _wants_json():
        return jsonify({'success': ok, 'message': message, **extra}), (status if not ok else 200)
    flash(message, 'success' if ok else 'warning')
    if session_id:
        return redirect(url_for('pos.session_detail', session_id=session_id))
    return redirect(url_for('pos.cards'))


def _int(v, default=0, lo=None):
    try:
        x = int(float(str(v).replace(',', '').strip()))
    except (TypeError, ValueError):
        return default
    return max(lo, x) if lo is not None else x


def _log(action, member, title, amount=None, method='system'):
    try:
        log_activity(action=action, entity_type='member', entity_id=member.id, title=title,
                     note=f'{member.name} | {member.card_number} | POS', amount=int(amount) if amount else None,
                     payment_method=method)
    except Exception as exc:
        print('Activity log error:', exc)


def _refresh_play(session_obj):
    """Play time already stopped: re-price it (a prepaid booking was linked or unlinked)."""
    if session_obj.end_time and session_obj.session_type in ('stadium', 'gaming'):
        minutes, price = compute_play_time_and_price(session_obj, Settings.query.first())
        session_obj.play_time_minutes, session_obj.play_time_price = minutes, price
        session_obj.calculate_total()


def attach_card(session_obj, query):
    """Attach the card matching `query` (code, scan or phone) to an open bill.

    Returns (ok, message). Links the member's prepaid online booking for this court, if any.
    """
    if session_obj.status != 'active':
        return False, 'This bill is already closed.'
    member = ms.find_member(query)
    if not member:
        return False, 'No membership card found for that code or phone number.'
    if member.display_status == 'frozen':
        return False, f'Card {member.card_number} ({member.name}) is frozen. Unfreeze it in the admin panel to use it.'
    if member.display_status == 'expired':
        return False, f'Card {member.card_number} ({member.name}) expired on {member.expires_on:%d %b %Y}. Renew it first.'
    ms.grant_monthly_perks(member)
    session_obj.member_id = member.id
    if not session_obj.customer_name:
        session_obj.customer_name = member.name
    if not session_obj.customer_phone:
        session_obj.customer_phone = member.phone
    message = f'Card {member.card_number} attached: {member.name}.'
    booking = ms.prepaid_booking_for(session_obj, member)
    if booking:
        session_obj.prepaid_booking_id = booking.id
        session_obj.prepaid_booking = booking
        _refresh_play(session_obj)
        message += (f' Online booking {booking.code} ({booking.duration_hours} h) was paid with card credit; '
                    f'only time beyond it is charged.')
    db.session.commit()
    return True, message


# ---------------------------------------------------------------------------
# A card on a bill
# ---------------------------------------------------------------------------
@pos_bp.route('/session/<int:session_id>/member', methods=['POST'])
def member_attach(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    data = request.get_json(silent=True) or request.form
    ok, message = attach_card(session_obj, (data.get('q') or '').strip())
    if ok and _wants_json():
        flash(message, 'success')   # the bill page reloads after the fetch and shows it
        return jsonify({'success': True, 'message': message, 'member': ms.pos_summary(session_obj.member)})
    return _reply(ok, message, session_obj.id, status=404 if not ok else 200)


@pos_bp.route('/session/<int:session_id>/member/remove', methods=['POST'])
def member_detach(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    if session_obj.status != 'active':
        return _reply(False, 'This bill is already closed.', session_obj.id, status=400)
    had_prepaid = bool(session_obj.prepaid_booking_id)
    session_obj.member_id = None
    session_obj.member_discount = 0
    session_obj.prepaid_booking_id = None
    session_obj.prepaid_booking = None
    if had_prepaid:
        _refresh_play(session_obj)
    session_obj.calculate_total()
    db.session.commit()
    return _reply(True, 'Membership card removed from this bill.', session_obj.id)


@pos_bp.route('/session/<int:session_id>/member/prepaid/remove', methods=['POST'])
def member_unlink_prepaid(session_id):
    """The linked online booking is not this game: charge the full time again."""
    session_obj = POSSession.query.get_or_404(session_id)
    if session_obj.status != 'active':
        return _reply(False, 'This bill is already closed.', session_obj.id, status=400)
    session_obj.prepaid_booking_id = None
    session_obj.prepaid_booking = None
    _refresh_play(session_obj)
    db.session.commit()
    return _reply(True, 'Online booking unlinked. Court time is charged in full.', session_obj.id)


@pos_bp.route('/members/api/lookup')
def member_lookup():
    """Card summary for the quick-sale screen (code, scan or phone)."""
    member = ms.find_member(request.args.get('q'))
    if not member:
        lost = ms.replaced_by(request.args.get('q'))
        if lost:
            return jsonify({'success': False, 'message': f'This card was replaced (reported lost). {lost.name} has a new card: '
                                                         'ask for it, or look them up by phone.'}), 409
        return jsonify({'success': False, 'message': 'No membership card found for that code or phone number.'}), 404
    if not member.can_use:
        state = 'frozen' if member.display_status == 'frozen' else 'expired'
        return jsonify({'success': False, 'message': f'Card {member.card_number} ({member.name}) is {state}.'}), 409
    ms.grant_monthly_perks(member)
    return jsonify({'success': True, 'member': ms.pos_summary(member)})


# ---------------------------------------------------------------------------
# Cards at the counter: look up, sell, top up
# ---------------------------------------------------------------------------
def _plans():
    return MembershipPlan.query.filter_by(is_active=True).order_by(MembershipPlan.sort_order, MembershipPlan.id).all()


@pos_bp.route('/cards')
def cards():
    q = (request.args.get('q') or '').strip()
    member = None
    if request.args.get('id'):
        member = db.session.get(Member, _int(request.args.get('id')))
    elif q:
        member = ms.find_member(q)
        lost = None if member else ms.replaced_by(q)
        if lost:
            flash(f'This card was replaced (reported lost). {lost.name} has a new card: ask for it, '
                  'or look them up by phone.', 'danger')
        elif not member:
            flash('No membership card found for that code or phone number.', 'warning')
    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    # created_at is stored in local time, like POS payments
    today = CardTransaction.query.filter(CardTransaction.created_at >= day_start, CardTransaction.money_in > 0).all()
    counter = {'cash': sum(t.money_in for t in today if t.method == 'cash'),
               'card': sum(t.money_in for t in today if t.method == 'card'),
               'sold': sum(1 for t in today if t.kind == 'purchase'),
               'topups': sum(1 for t in today if t.kind == 'topup')}
    art = None
    if member:
        ms.grant_monthly_perks(member)
        from app.services.card_design import card_svg
        s = Settings.query.first()
        art = card_svg(member, site_name=(s.site_name if s else None) or 'Alpago', show_balance=True, uid='pc')
    return render_template(
        'pos/cards.html', q=q, m=member, art=art, summary=ms.pos_summary(member) if member else None,
        ledger=member.transactions.limit(12).all() if member else [], plans=_plans(), counter=counter,
        court=ms.court_progress(member) if member else None, lounge=ms.lounge_progress(member) if member else None,
        bonus=ms.topup_bonus(member) if member else (0, None),
        can_manage=current_user.has_perm('can_manage_members'))


@pos_bp.route('/cards/sell', methods=['POST'])
def card_sell():
    f = request.form
    name, phone = (f.get('name') or '').strip(), (f.get('phone') or '').strip()
    if not name or len(ms.phone_key(phone)) < 7:
        flash('Enter the member\'s name and phone number.', 'warning')
        return redirect(url_for('pos.cards'))
    existing = ms.find_member(phone)
    if existing and f.get('confirm_duplicate') != '1':
        flash(f'{existing.name} already has a card with this phone number ({existing.card_number}).', 'warning')
        return redirect(url_for('pos.cards', id=existing.id))
    plan = db.session.get(MembershipPlan, _int(f.get('plan_id'))) or ms.default_plan()
    pin = (f.get('pin') or '').strip()
    if pin and (not pin.isdigit() or not 4 <= len(pin) <= 6):
        flash('The PIN must be 4 to 6 digits.', 'warning')
        return redirect(url_for('pos.cards'))
    paid = f.get('paid_method') if f.get('paid_method') in ('cash', 'card') else 'cash'
    topup_method = f.get('topup_method') if f.get('topup_method') in ('cash', 'card') else paid
    try:
        m = ms.sell_card(name, phone, plan=plan, paid_method=paid, topup=_int(f.get('topup'), 0, 0),
                         topup_method=topup_method, pin=pin or None, user_id=current_user.id)
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('pos.cards'))
    _log('sell_card', m, 'Sold membership card', plan.price, paid)
    flash(f'Card {m.card_number} created for {m.name}. Balance: {m.balance:,.0f} IQD.', 'success')
    if f.get('print') == '1':
        tx = ms.last_receipt(m, ('purchase',))
        return redirect(url_for('admin.member_receipt', member_id=m.id, tx_id=tx.id, autoprint=1, back='pos'))
    return redirect(url_for('pos.cards', id=m.id, new=1))


@pos_bp.route('/cards/<int:member_id>/nfc', methods=['POST'])
def card_nfc(member_id):
    """Link an NFC card / sticker / key ring: the reader types its number into the box."""
    m = db.session.get(Member, member_id)
    if not m:
        flash('Card not found.', 'warning')
        return redirect(url_for('pos.cards'))
    try:
        ms.link_nfc(m, request.form.get('nfc_uid'))
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        flash(f'NFC tag linked to {m.name}. Tap it on the reader to find the card.', 'success')
    return redirect(url_for('pos.cards', id=m.id))


@pos_bp.route('/cards/<int:member_id>/topup', methods=['POST'])
def card_topup(member_id):
    m = db.session.get(Member, member_id)
    if not m:
        flash('Card not found.', 'warning')
        return redirect(url_for('pos.cards'))
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    try:
        added, bonus = ms.top_up(m, _int(request.form.get('amount'), 0), method, user_id=current_user.id,
                                 note='Top-up at the POS')
    except ms.CardError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('card_topup', m, 'Card top-up', added - bonus, method)
        flash(f'{added:,.0f} IQD added' + (f', including a {bonus:,} IQD bonus' if bonus else '')
              + f'. New balance: {m.balance:,.0f} IQD.', 'success')
        if request.form.get('print') == '1':
            back = request.form.get('back_session')
            tx = ms.last_receipt(m, ('topup',))
            return redirect(url_for('admin.member_receipt', member_id=m.id, tx_id=tx.id, autoprint=1,
                                    back=f'session-{back}' if back and back.isdigit() else 'pos'))
    back = request.form.get('back_session')
    if back and back.isdigit():
        return redirect(url_for('pos.session_detail', session_id=int(back)))
    return redirect(url_for('pos.cards', id=m.id))
