"""Admin: gift cards (endpoints admin.gift*), for staff who use the POS.

Mark a gift paid when the money is taken (the only moment it counts as money in), sell one at
the counter, put what is left on a member card, cancel.

Gifts are spent at the till (POS > Gift card), so the bill shows what they paid. Taking value
here without a bill, giving such a use back, and giving money back to the buyer are for managers
only (admin or super admin), always with a reason.
"""
from datetime import datetime, timedelta

from flask import render_template, request, redirect, url_for, flash, abort, session
from flask_login import login_required, current_user
from sqlalchemy import or_

from app import db
from app.models.gift_card import GiftCard, GiftUse, clean_code
from app.routes.admin import admin_bp
from app.services import gift_service as gs
from app.services import site_extras
from app.services.activity_service import log_activity
from app.utils.permissions import permission_required

PERM = 'can_use_pos'
STATUSES = ('unpaid', 'active', 'used', 'cancelled')
EXPIRING = 'expiring'       # a filter, not a status: active, value left, expires within a month


def _gift_or_404(gift_id):
    return db.session.get(GiftCard, gift_id) or abort(404)


def _log(action, gift, title, amount=None, method='system'):
    try:
        log_activity(action=action, entity_type='gift_card', entity_id=gift.id, title=title,
                     note=f'{gift.number} | {gift.code if gift.status != "unpaid" else ""} | {gift.from_name} -> {gift.to_name}',
                     amount=int(amount) if amount else None, payment_method=method)
    except Exception as exc:
        print('Activity log error:', exc)


def _is_manager():
    return bool(getattr(current_user, 'is_admin_role', False))


def _managers_only(gift=None):
    flash('Only a manager can do this. Take gift cards at the till (POS > Gift card).', 'danger')
    return _back(gift)


def _back(gift=None):
    status = request.form.get('back_status') or None
    return redirect(url_for('admin.gifts', status=status, q=request.form.get('back_q') or None)
                    + (f'#gift-{gift.id}' if gift else ''))


@admin_bp.route('/gifts')
@login_required
@permission_required(PERM)
def gifts():
    status = request.args.get('status') if request.args.get('status') in STATUSES + (EXPIRING,) else None
    q = (request.args.get('q') or '').strip()
    today = site_extras.now().date()
    expiring_ids = [g.id for g in gs.expiring(today=today)]
    query = GiftCard.query
    if status == EXPIRING:
        query = query.filter(GiftCard.id.in_(expiring_ids or [0]))
    elif status:
        query = query.filter_by(status=status)
    if q:
        code = clean_code(q)
        digits = ''.join(ch for ch in q if ch.isdigit())
        conds = [GiftCard.to_name.ilike(f'%{q}%'), GiftCard.from_name.ilike(f'%{q}%')]
        if code:
            conds.append(GiftCard.code == code)
        if q.upper().startswith('G') and digits:
            conds.append(GiftCard.id == int(digits))
        if len(digits) >= 4:
            conds.append(GiftCard.buyer_phone.like(f'%{digits[-7:]}%'))
        query = query.filter(or_(*conds))
    order = (GiftCard.expires_on, GiftCard.id) if status == EXPIRING else (GiftCard.created_at.desc(),)
    rows = query.order_by(*order).limit(200).all()
    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    sold = (db.session.query(db.func.coalesce(db.func.sum(GiftCard.amount), 0))
            .filter(GiftCard.paid_at >= month_start, GiftCard.status != 'cancelled').scalar())
    open_value = (db.session.query(db.func.coalesce(db.func.sum(GiftCard.balance), 0))
                  .filter(GiftCard.status == 'active').scalar())
    counts = dict(db.session.query(GiftCard.status, db.func.count(GiftCard.id)).group_by(GiftCard.status).all())
    counts[EXPIRING] = len(expiring_ids)
    return render_template('admin/gifts.html', rows=rows, status=status, q=q, statuses=STATUSES, counts=counts,
                           sold=sold, open_value=open_value, today=today, remind_days=gs.remind_window(),
                           gifts_on=site_extras.flag('x_gifts_on'), amounts=gs.amounts(), styles=gs.STYLES,
                           min_amount=gs.MIN_AMOUNT, max_amount=gs.MAX_AMOUNT,
                           open_sell=request.args.get('sell') == '1', new_id=request.args.get('new', type=int),
                           is_manager=_is_manager(), day=timedelta(days=1))


@admin_bp.route('/gifts/sell', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_sell():
    """Sell a gift at the counter: take the money, and the gift is ready to use and to send."""
    if not site_extras.flag('x_gifts_on'):
        flash('Gift cards are switched off (Admin > Website > Extras).', 'warning')
        return redirect(url_for('admin.gifts'))
    f = request.form
    amount = f.get('amount_custom') if f.get('amount') == 'other' else f.get('amount')
    try:
        gift = gs.sell_at_counter(amount, f.get('style'), f.get('to_name'), f.get('from_name'), f.get('message'),
                                  f.get('phone'), f.get('method'), user_id=current_user.id)
    except gs.GiftError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.gifts', sell=1))
    _log('gift_paid', gift, 'Gift card sold at the counter', gift.amount, gift.paid_method)
    flash(f'{gift.number} sold: {int(gift.amount):,} IQD ({gift.paid_method}). Code {gift.code}. '
          'Print the receipt for the buyer, then open its gift page to print it or send the link.', 'success')
    if f.get('print') == '1':
        return redirect(url_for('admin.gift_receipt', gift_id=gift.id, autoprint=1))
    return redirect(url_for('admin.gifts', q=gift.code, new=gift.id) + f'#gift-{gift.id}')


@admin_bp.route('/gifts/<int:gift_id>/receipt')
@login_required
@permission_required(PERM)
def gift_receipt(gift_id):
    """An 80mm till receipt for the buyer of a paid gift: what was paid, how, and until when it can be used."""
    from app.models.settings import Settings
    from app.models.user import User
    gift = _gift_or_404(gift_id)
    if not gift.paid_at:
        flash('This gift is not paid yet, so it has no receipt.', 'warning')
        return redirect(url_for('admin.gifts', q=gift.code) + f'#gift-{gift.id}')
    seller = db.session.get(User, gift.paid_by_id) if gift.paid_by_id else None
    return render_template('admin/gift_receipt.html', gift=gift, settings=Settings.query.first(), seller=seller,
                           back_url=url_for('admin.gifts', q=gift.code, new=gift.id) + f'#gift-{gift.id}')


@admin_bp.route('/gifts/<int:gift_id>/extend', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_extend(gift_id):
    """Move the use-by date later. Managers only, with a reason: it keeps value usable for longer."""
    gift = _gift_or_404(gift_id)
    if not _is_manager():
        return _managers_only(gift)
    reason = (request.form.get('reason') or '').strip()
    try:
        old = gs.extend(gift, request.form.get('until'), reason, user_id=current_user.id)
    except gs.GiftError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('gift_extended', gift, f'Gift card extended to {gift.expires_on:%d/%m/%Y}: {reason}'[:200], gift.balance, 'system')
        flash(f'{gift.number} can now be used until {gift.expires_on:%d %b %Y}'
              + (f' (was {old:%d %b %Y}).' if old else '.'), 'success')
    return _back(gift)


@admin_bp.route('/gifts/<int:gift_id>/remind', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_remind(gift_id):
    """Open WhatsApp to the buyer with a reminder, and note that staff sent one."""
    gift = _gift_or_404(gift_id)
    url = gs.whatsapp_reminder_url(gift, session.get('lang', 'en')) if gift.usable(site_extras.now().date()) else None
    if not url:
        flash('This gift has no phone to message, or nothing left to use.', 'warning')
        return _back(gift)
    gift.reminded_at = datetime.now()
    db.session.commit()
    _log('gift_reminded', gift, 'Buyer reminded on WhatsApp that the gift expires soon', gift.balance, 'system')
    return redirect(url)


@admin_bp.route('/gifts/<int:gift_id>/paid', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_paid(gift_id):
    gift = _gift_or_404(gift_id)
    try:
        gs.mark_paid(gift, request.form.get('method'), user_id=current_user.id)
    except gs.GiftError as exc:
        flash(str(exc), 'warning')
    else:
        _log('gift_paid', gift, 'Gift card sold', gift.amount, gift.paid_method)
        flash(f'{gift.number} is paid. Its code is {gift.code}; the buyer can now send the gift page.', 'success')
    return _back(gift)


@admin_bp.route('/gifts/<int:gift_id>/use', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_use(gift_id):
    """Take value without a POS bill. Managers only, with a reason: normally a gift pays at the till."""
    gift = _gift_or_404(gift_id)
    if not _is_manager():
        return _managers_only(gift)
    note = (request.form.get('note') or '').strip()
    if len(note) < 3:
        flash('Write why value is taken without a bill.', 'warning')
        return _back(gift)
    try:
        row = gs.use(gift, request.form.get('amount'), note, user_id=current_user.id)
    except gs.GiftError as exc:
        flash(str(exc), 'warning')
    else:
        _log('gift_used', gift, f'Gift card used without a bill: {note}'[:200], row.amount, 'gift')
        flash(f'{int(row.amount):,} IQD taken from {gift.code}. Left: {int(gift.balance):,} IQD.', 'success')
    return _back(gift)


@admin_bp.route('/gifts/<int:gift_id>/to-card', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_to_card(gift_id):
    gift = _gift_or_404(gift_id)
    from app.services import membership_service as ms
    member = ms.find_member(request.form.get('card') or '')
    if not member:
        flash('No member card found with that number.', 'warning')
        return _back(gift)
    try:
        left = gs.to_card(gift, member, user_id=current_user.id)
    except (gs.GiftError, ms.CardError) as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        _log('gift_to_card', gift, f'Gift card put on card {member.card_number}', left, 'gift')
        flash(f'{left:,} IQD from {gift.code} is now credit on {member.name}\'s card ({member.card_number}).', 'success')
    return _back(gift)


@admin_bp.route('/gifts/uses/<int:use_id>/undo', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_use_undo(use_id):
    row = db.session.get(GiftUse, use_id) or abort(404)
    if not _is_manager():
        return _managers_only(row.gift)
    try:
        gs.undo(row, user_id=current_user.id)
    except gs.GiftError as exc:
        flash(str(exc), 'warning')
    else:
        _log('gift_undo', row.gift, 'Gift card use given back', row.amount, 'gift')
        flash(f'{int(row.amount):,} IQD is back on {row.gift.code}.', 'success')
    return _back(row.gift)


@admin_bp.route('/gifts/<int:gift_id>/cancel', methods=['POST'])
@login_required
@permission_required(PERM)
def gift_cancel(gift_id):
    """Unpaid: anyone with the POS can drop it. Paid: a manager gives back what is left, with a reason."""
    gift = _gift_or_404(gift_id)
    if gift.status != 'unpaid' and not _is_manager():
        return _managers_only(gift)
    reason = (request.form.get('reason') or '').strip()
    try:
        refund = gs.cancel(gift, reason, user_id=current_user.id, method=request.form.get('method') or None)
    except gs.GiftError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
    else:
        row = GiftUse.query.filter_by(gift_id=gift.id, kind='refund').first() if refund else None
        how = row.method if row else None
        _log('gift_cancelled', gift, ('Gift card refunded: ' + reason)[:200] if refund else 'Gift card cancelled (unpaid)',
             -refund if refund else None, how or 'system')
        flash(f'{gift.number} cancelled.' + (f' Give the buyer {refund:,} IQD back in {how}.' if refund else ''),
              'success')
    return _back(gift)
