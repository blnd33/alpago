from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, make_response
from flask_login import login_required
from app import db

from app.models.product import Product
from app.models.category import Category
from app.models.stadium import Stadium
from app.models.table import Table
from app.models.gaming_station import GamingStation
from app.models.settings import Settings
from app.models.pos_session import POSSession
from app.models.pos_order import POSOrder, POSOrderItem
from app.models.manual_debt import ManualDebt
from app.models.pos_payment import POSPayment

from datetime import datetime, timedelta
import math
import csv
from io import StringIO

pos_bp = Blueprint('pos', __name__, url_prefix='/pos')

from flask_login import current_user  # noqa: E402
from app.utils.permissions import permission_required  # noqa: E402
from app.translations_legacy import server_text as _tr
from app.services.stock_alerts import stock_dropped  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.utils.formatting import format_clock  # noqa: E402


@pos_bp.before_request
def _pos_access():
    """Every POS screen needs a signed-in user with POS access."""
    if not current_user.is_authenticated:
        return redirect(url_for('auth.login', next=request.path))
    if not current_user.has_perm('can_use_pos'):
        if request.is_json or request.method != 'GET':
            return jsonify({'success': False, 'message': 'No POS access'}), 403
        flash('Your account does not have POS access.', 'danger')
        return redirect(url_for('admin.admin_home'))


# ---------- Helper: حساب وقت اللعب والسعر تلقائياً ----------
def compute_play_time_and_price(session: POSSession, settings: Settings):
    """
    Billing for stadium and gaming sessions:
    - Minimum 1 hour, round up (ceil)
    - Price per hour from the station/stadium record, else settings, else 40000
    - If end_time exists while status == 'active' => freeze calc on end_time
    """
    if session.session_type not in ('stadium', 'gaming'):
        return 0, 0

    if not session.start_time:
        session.start_time = datetime.now()

    if session.status == 'active' and session.end_time:
        end_point = session.end_time
    else:
        end_point = datetime.now()

    minutes = int((end_point - session.start_time).total_seconds() // 60)
    minutes = max(0, minutes)

    # A court booking already paid online with card credit covers its hours.
    from app.services.membership_service import billable_hours as _billable, prepaid_hours
    billable_hours = _billable(minutes, prepaid_hours(session))

    price_per_hour = 0.0
    try:
        if session.session_type == 'stadium' and session.stadium_id:
            st = Stadium.query.get(session.stadium_id)
            if st and st.price_per_hour:
                price_per_hour = float(st.price_per_hour)
        elif session.session_type == 'gaming' and session.gaming_station_id:
            station = GamingStation.query.get(session.gaming_station_id)
            if station and station.price_per_hour:
                price_per_hour = float(station.price_per_hour)
    except Exception:
        pass

    if not price_per_hour:
        price_per_hour = float(getattr(settings, "price_per_hour", 0) or 0)

    if not price_per_hour:
        price_per_hour = 40000.0

    play_price = int(round(billable_hours * price_per_hour, 0))
    return minutes, play_price


# ==================== HOME ====================
@pos_bp.route('/')
@login_required
def index():
    stadiums = Stadium.query.filter_by(is_active=True, show_in_pos=True).order_by(Stadium.id.asc()).all()
    tables = Table.query.filter_by(is_active=True).order_by(Table.id.asc()).all()

    settings = Settings.query.first()
    active_sessions = POSSession.query.filter_by(status='active').all()

    stadium_sessions = {s.stadium_id: s for s in active_sessions if s.session_type == 'stadium' and s.stadium_id}
    table_sessions = {s.table_id: s for s in active_sessions if s.session_type == 'table' and s.table_id}

    stadium_live = {}
    for st_id, sess in stadium_sessions.items():
        minutes, price = compute_play_time_and_price(sess, settings)
        stadium_live[st_id] = {"minutes": minutes, "price": price}

    # Courts closed right now (maintenance, events, tournaments)
    from app.models.court_block import blocks_between
    now = datetime.now()
    closures = {}
    for st in stadiums:
        current = blocks_between(now, now + timedelta(minutes=1), st.id)
        if current:
            closures[st.id] = current[0]

    low_stock = [p for p in Product.query.filter(Product.is_active.is_(True), Product.show_in_pos.is_(True)).all()
                 if p.is_low_stock(settings)]

    return render_template(
        'pos/index.html',
        closures=closures,
        low_stock=low_stock,
        now=now,
        stadiums=stadiums,
        tables=tables,
        stadium_sessions=stadium_sessions,
        table_sessions=table_sessions,
        stadium_live=stadium_live,
        settings=settings
    )


# ==================== START SESSION ====================
@pos_bp.route('/start-session', methods=['POST'])
@login_required
def start_session():
    session_type = (request.form.get('session_type') or '').strip()
    location_id = request.form.get('location_id')
    customer_name = (request.form.get('customer_name') or '').strip()
    customer_phone = (request.form.get('customer_phone') or '').strip()

    if not location_id:
        flash(_tr('الرجاء اختيار موقع!'), 'error')
        return redirect(url_for('pos.index'))

    try:
        location_id_int = int(location_id)
    except Exception:
        flash(_tr('المعرف غير صحيح!'), 'error')
        return redirect(url_for('pos.index'))

    if session_type == 'stadium':
        existing = (POSSession.query
            .filter_by(session_type='stadium', stadium_id=location_id_int, status='active')
            .order_by(POSSession.id.desc())
            .first())

        if existing:
            if existing.end_time:
                flash(_tr('يوجد جلسة منتهية اللعب ولم يتم الدفع بعد. الرجاء إنهاء الدفع أو إلغاء الجلسة.'), 'warning')
            else:
                flash(_tr('يوجد جلسة نشطة بالفعل لهذا الملعب.'), 'info')
            return redirect(url_for('pos.session_detail', session_id=existing.id))

        session_obj = POSSession(
            session_type='stadium',
            stadium_id=location_id_int,
            customer_name=customer_name,
            customer_phone=customer_phone,
            start_time=datetime.now(),
            end_time=None,
            status='active'
        )

    elif session_type == 'table':
        existing = (POSSession.query
            .filter_by(session_type='table', table_id=location_id_int, status='active')
            .order_by(POSSession.id.desc())
            .first())

        if existing:
            if existing.end_time:
                flash(_tr('يوجد جلسة منتهية ولم يتم الدفع بعد. الرجاء إنهاء الدفع أو إلغاء الجلسة.'), 'warning')
            else:
                flash(_tr('يوجد جلسة نشطة بالفعل لهذه الطاولة.'), 'info')
            return redirect(url_for('pos.session_detail', session_id=existing.id))

        session_obj = POSSession(
            session_type='table',
            table_id=location_id_int,
            customer_name=customer_name,
            customer_phone=customer_phone,
            start_time=datetime.now(),
            end_time=None,
            status='active'
        )

    else:
        flash(_tr('نوع جلسة غير صحيح!'), 'error')
        return redirect(url_for('pos.index'))

    db.session.add(session_obj)
    db.session.commit()

    flash(_tr('تم بدء الجلسة بنجاح ✅'), 'success')
    card_code = (request.form.get('card') or '').strip()
    if card_code and members_on():
        from app.routes.pos_members import attach_card
        ok, message = attach_card(session_obj, card_code)
        flash(message, 'success' if ok else 'warning')
    return redirect(url_for('pos.session_detail', session_id=session_obj.id))


# ==================== SESSION DETAILS ====================
@pos_bp.route('/session/<int:session_id>')
@login_required
def session_detail(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    products = Product.query.filter_by(is_active=True, show_in_pos=True).all()
    categories = Category.query.all()
    settings = Settings.query.first()

    station_price = None
    if session_obj.session_type == 'stadium' and session_obj.stadium_id:
        st = Stadium.query.get(session_obj.stadium_id)
        station_price = float(st.price_per_hour or 0) if st else 0
    elif session_obj.session_type == 'gaming' and session_obj.gaming_station_id:
        station = GamingStation.query.get(session_obj.gaming_station_id)
        station_price = float(station.price_per_hour or 0) if station else 0

    play_minutes, play_price = compute_play_time_and_price(session_obj, settings)

    from app.services import membership_service as ms
    member = _session_member(session_obj)

    return render_template(
        'pos/session.html',
        session=session_obj,
        products=products,
        categories=categories,
        settings=settings,
        stadium_price_per_hour=station_price,
        play_minutes=play_minutes,
        play_price=play_price,
        members_enabled=members_on(),
        card=ms.pos_summary(member),
        prepaid=session_obj.prepaid_booking if member and session_obj.prepaid_booking_id else None,
        prepaid_hours=ms.prepaid_hours(session_obj) if member else 0,
        prepaid_grace=ms.PREPAID_GRACE_MINUTES,
        free_hour_price=station_hour_price(session_obj, settings),
        gifts_enabled=gifts_on(),
    )


# ==================== FINISH PLAY ====================
@pos_bp.route('/session/<int:session_id>/finish-play', methods=['POST'])
@login_required
def finish_play(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    settings = Settings.query.first()

    if session_obj.status != 'active':
        flash(_tr('الجلسة ليست فعّالة'), 'warning')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    if session_obj.session_type not in ('stadium', 'gaming'):
        flash(_tr('إنهاء اللعب متاح فقط للملاعب والألعاب'), 'warning')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    if session_obj.end_time:
        flash(_tr('تم إنهاء اللعب مسبقاً ✅'), 'info')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    session_obj.end_time = datetime.now()

    minutes, price = compute_play_time_and_price(session_obj, settings)

    if hasattr(session_obj, "play_time_minutes"):
        session_obj.play_time_minutes = minutes
    if hasattr(session_obj, "play_time_price"):
        session_obj.play_time_price = price

    session_obj.calculate_total()
    db.session.commit()

    flash(_tr('تم إنهاء وقت اللعب ✅ (يمكنك الآن إضافة منتجات ثم إنهاء الدفع)'), 'success')
    return redirect(url_for('pos.session_detail', session_id=session_obj.id))


# ==================== ADD ITEM ====================
@pos_bp.route('/session/<int:session_id>/add-item', methods=['POST'])
@login_required
def add_item(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    if session_obj.status != 'active':
        return jsonify({'success': False, 'message': _tr('الجلسة مغلقة!')})

    product_id = request.form.get('product_id')
    quantity = int(request.form.get('quantity', 1) or 1)
    quantity = max(1, quantity)

    product = Product.query.get(product_id)
    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود!')})

    if product.stock is not None and product.stock < quantity:
        return jsonify({'success': False, 'message': _tr('المخزون غير كافي! المتبقي: {p0}', p0=product.stock)})

    current_order = POSOrder.query.filter_by(session_id=session_id, status='pending').first()
    if not current_order:
        current_order = POSOrder(session_id=session_id, status='pending')
        db.session.add(current_order)
        db.session.flush()

    existing_item = POSOrderItem.query.filter_by(order_id=current_order.id, product_id=product.id).first()
    if existing_item:
        existing_item.quantity += quantity
    else:
        db.session.add(POSOrderItem(
            order_id=current_order.id,
            product_id=product.id,
            quantity=quantity,
            price=product.price
        ))

    before = product.stock
    if product.stock is not None:
        product.stock -= quantity

    current_order.calculate_total()
    session_obj.calculate_total()
    db.session.commit()

    return jsonify({'success': True, 'message': _tr('تم إضافة المنتج ✅'),
                    'stock_warning': stock_dropped(product, before)})


# ==================== REMOVE ITEM ====================
@pos_bp.route('/session/<int:session_id>/remove-item/<int:item_id>', methods=['POST'])
@login_required
def remove_item(session_id, item_id):
    session_obj = POSSession.query.get_or_404(session_id)
    if session_obj.status != 'active':
        return jsonify({'success': False, 'message': _tr('الجلسة مغلقة!')})

    item = POSOrderItem.query.get_or_404(item_id)
    product = item.product

    if product and product.stock is not None:
        product.stock += int(item.quantity or 0)

    order = item.order
    db.session.delete(item)

    order.calculate_total()
    session_obj.calculate_total()
    db.session.commit()

    return jsonify({'success': True})


# ==================== UPDATE QUANTITY ====================
@pos_bp.route('/session/<int:session_id>/update-quantity', methods=['POST'])
@login_required
def update_quantity(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    if session_obj.status != 'active':
        return jsonify({'success': False, 'message': _tr('الجلسة مغلقة!')})

    item_id = request.form.get('item_id')
    new_qty = int(request.form.get('quantity', 1) or 1)

    item = POSOrderItem.query.get_or_404(item_id)
    product = item.product

    old_qty = int(item.quantity or 0)
    before = product.stock if product else None

    if new_qty <= 0:
        if product and product.stock is not None:
            product.stock += old_qty
        db.session.delete(item)
    else:
        delta = new_qty - old_qty
        if delta > 0:
            if product and product.stock is not None and product.stock < delta:
                return jsonify({'success': False, 'message': _tr('المخزون غير كافي! المتبقي: {p0}', p0=product.stock)})
            if product and product.stock is not None:
                product.stock -= delta
        elif delta < 0:
            if product and product.stock is not None:
                product.stock += (-delta)

        item.quantity = new_qty

    item.order.calculate_total()
    session_obj.calculate_total()
    db.session.commit()

    warning = stock_dropped(product, before) if product and before is not None and new_qty > old_qty else None
    return jsonify({'success': True, 'stock_warning': warning})


# ==================== CLOSE SESSION ====================
@pos_bp.route('/session/<int:session_id>/close', methods=['POST'])
@login_required
def close_session(session_id):
    from app.services import membership_service as ms
    session_obj = POSSession.query.get_or_404(session_id)
    settings = Settings.query.first()

    if session_obj.status != 'active':
        flash(_tr('الجلسة ليست فعّالة'), 'warning')
        return redirect(url_for('pos.receipt', session_id=session_obj.id))

    member = _session_member(session_obj)
    payment_method  = request.form.get('payment_method', 'cash')
    manual_discount = float(request.form.get('manual_discount', 0) or 0)
    discount_note   = (request.form.get('discount_note') or '').strip()
    use_free_hour   = request.form.get('use_free_hour') == '1'
    card_pin        = (request.form.get('card_pin') or '').strip()
    gift_code       = (request.form.get('gift_code') or '').strip()
    gift_rest       = (request.form.get('gift_rest_method') or '').strip()

    split_parts = None
    if payment_method == 'split':
        split_parts = parse_split_parts(request.form, allow_credit=member is not None, allow_gift=gifts_on())
        if not split_parts:
            flash('Split the bill between at least two people, each with an amount.', 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))
    elif payment_method == 'credit':
        if member is None:
            flash('Attach a membership card to pay with card credit.', 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))
    elif payment_method == 'gift':
        if not gifts_on():
            flash('Gift cards are switched off (Admin > Website > Extras).', 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))
        if not gift_code:
            flash('Type the gift card code.', 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))
    elif payment_method not in ('cash', 'card'):
        payment_method = 'cash'

    session_obj.payment_method  = payment_method
    session_obj.manual_discount = manual_discount

    # time calc
    if session_obj.session_type == 'stadium':
        already_has_fixed_play = bool(session_obj.end_time)
        if not already_has_fixed_play:
            session_obj.end_time = datetime.now()
        play_minutes, play_price = compute_play_time_and_price(session_obj, settings)
        session_obj.play_time_minutes = play_minutes
        session_obj.play_time_price = play_price
    else:
        session_obj.end_time = datetime.now()

    session_obj.auto_discount = compute_auto_discount(session_obj, settings)

    # Membership card: member discounts and the free-hour reward
    reward, member_note = _apply_member_discount(session_obj, member, settings, use_free_hour=use_free_hour)
    session_obj.discount_note = ' · '.join(x for x in (discount_note, member_note) if x)[:200] or None

    session_obj.calculate_total()
    total = session_obj.total_amount

    allocated = allocate_split(split_parts, total) if split_parts else []
    try:
        if payment_method == 'gift':
            payment_method, allocated, gift_takes = plan_gift_payment(total, gift_code, gift_rest, member)
            session_obj.payment_method = payment_method
        else:
            gift_takes = gift_takes_for_split(allocated)
    except gs.GiftError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))
    if payment_method == 'credit':
        credit_due = float(total or 0)
    else:
        credit_due = float(sum(a for _, m, a, _c in allocated if m == 'credit'))
    if credit_due > 0:
        try:
            ms.check_pos_credit(member, credit_due, card_pin)
        except ms.CardError as exc:
            db.session.rollback()
            flash(str(exc), 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    for order in session_obj.orders:
        order.status = 'delivered'

    session_obj.status = 'paid'
    for payer, method, amount, _code in allocated:
        db.session.add(POSPayment(session_id=session_obj.id, payer=payer, method=method, amount=amount))
    try:
        for gift, amount in gift_takes:
            gs.pos_take(gift, amount, session_obj, user_id=current_user.id)
    except gs.GiftError as exc:      # the gift was used elsewhere a moment ago
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))
    if credit_due > 0:
        ms.spend(member, credit_due, note=f'POS bill #{session_obj.id} · {session_obj.get_location_name()}',
                 check_pin_now=False, pos_session_id=session_obj.id, user_id=current_user.id, commit=False)
    if session_obj.prepaid_booking and session_obj.prepaid_booking.status == 'confirmed':
        session_obj.prepaid_booking.status = 'completed'
    db.session.commit()

    _after_member_payment(session_obj, member, reward)

    flash(_tr('تم إغلاق الجلسة بنجاح ✅'), 'success')
    return redirect(url_for('pos.receipt', session_id=session_obj.id))


def compute_auto_discount(session_obj, settings):
    """Happy-hour discount on play time when the session started inside the discount window."""
    discount_percentage = int(getattr(settings, "discount_percentage", 0) or 0)
    discount_start      = getattr(settings, "discount_start_hour", None)
    discount_end        = getattr(settings, "discount_end_hour", None)
    discount_start      = 12 if discount_start is None else int(discount_start)
    discount_end        = 16 if discount_end is None else int(discount_end)
    try:
        play_price_for_discount = int(getattr(session_obj, "play_time_price", 0) or 0)
        start_hour = session_obj.start_time.hour if session_obj.start_time else datetime.now().hour
        if discount_start <= discount_end:
            in_window = discount_start <= start_hour < discount_end
        else:  # window crosses midnight, e.g. 22 -> 2
            in_window = start_hour >= discount_start or start_hour < discount_end
        if in_window and discount_percentage > 0 and play_price_for_discount > 0:
            return int(round(play_price_for_discount * (discount_percentage / 100.0), 0))
    except Exception:
        pass
    return 0


# ==================== MEMBERSHIP CARD HELPERS ====================
def members_on():
    s = Settings.query.first()
    return bool(s.module_on('members')) if s else True


def _session_member(session_obj):
    """The card attached to this bill, if the Members module is on."""
    if not session_obj.member_id or not members_on():
        return None
    return session_obj.member


def station_hour_price(session_obj, settings):
    price = 0.0
    if session_obj.session_type == 'stadium' and session_obj.stadium:
        price = float(session_obj.stadium.price_per_hour or 0)
    elif session_obj.session_type == 'gaming' and session_obj.gaming_station:
        price = float(session_obj.gaming_station.price_per_hour or 0)
    return price or float(getattr(settings, 'price_per_hour', 0) or 0) or 40000.0


def _apply_member_discount(session_obj, member, settings, use_free_hour=False):
    """Set session.member_discount from the card. Returns (free-hour reward to use, note)."""
    from app.services import membership_service as ms
    if member is None:
        session_obj.member_discount = 0
        return None, ''
    amount, note, reward = ms.pos_member_discount(session_obj, member, use_free_hour=use_free_hour,
                                                  hour_price=station_hour_price(session_obj, settings))
    session_obj.member_discount = amount
    return reward, note


def _after_member_payment(session_obj, member, reward=None):
    """Stamps and the used free hour, once the bill is paid. Never blocks the receipt."""
    if member is None:
        return {}
    from app.services import membership_service as ms
    try:
        return ms.after_pos_payment(session_obj, member, reward=reward)
    except Exception as exc:
        db.session.rollback()
        print('Membership stamps error:', exc)
        return {}


# ==================== SPLIT PAYMENT HELPERS ====================
def parse_split_parts(form, allow_credit=False, allow_gift=False):
    """[(payer, method, amount, gift_code)] from the payment form, or None when it is not a usable split.

    With a membership card on the bill a part can be paid from card credit ('credit'); with gift
    cards on, a part can be paid from a gift card ('gift', with that row's code).
    """
    names = form.getlist('split_payer')
    methods = form.getlist('split_method')
    amounts = form.getlist('split_amount')
    codes = form.getlist('split_gift_code')
    allowed = ('cash', 'card') + (('credit',) if allow_credit else ()) + (('gift',) if allow_gift else ())
    parts = []
    for i, raw in enumerate(amounts):
        try:
            amount = float(str(raw).replace(',', '').strip() or 0)
        except ValueError:
            amount = 0
        if amount <= 0:
            continue
        method = methods[i] if i < len(methods) and methods[i] in allowed else 'cash'
        payer = (names[i] if i < len(names) else '').strip()[:100] or f'Player {len(parts) + 1}'
        code = (codes[i] if i < len(codes) else '').strip() if method == 'gift' else ''
        parts.append((payer, method, amount, code))
    return parts if len(parts) >= 2 else None


def allocate_split(parts, total):
    """Share the server's final total between the parts in proportion to what the cashier entered.

    When the cashier's amounts add up to the total (the normal case) they are kept as is;
    if the bill changed by a few dinars in between, the difference is spread fairly and
    the last part absorbs the rounding.
    """
    total = int(round(float(total or 0)))
    entered = sum(p[2] for p in parts) or 1
    out, given = [], 0
    for i, (payer, method, amount, *extra) in enumerate(parts):
        share = total - given if i == len(parts) - 1 else int(round(total * amount / entered))
        given += share
        out.append((payer, method, max(0, share), *extra))
    return out


# ==================== GIFT CARD PAYMENT HELPERS ====================
def gifts_on():
    from app.services import site_extras
    return bool(site_extras.flag('x_gifts_on'))


def plan_gift_payment(total, code, rest_method, member):
    """The bill paid with one gift card: (payment_method, allocated parts, [(gift, amount)]).

    If the gift covers the bill it is a plain 'gift' bill. If not, the gift pays what it has and
    the rest is paid by rest_method; that is stored as a two-part split so the till counts each
    part under its own method.
    """
    gift = gs.for_pos(code)
    total = int(round(float(total or 0)))
    take = min(int(gift.balance or 0), total)
    rest = total - take
    takes = [(gift, take)] if take > 0 else []
    if rest <= 0:
        return 'gift', [], takes
    allowed = ('cash', 'card', 'credit') if member is not None else ('cash', 'card')
    if rest_method not in allowed:
        raise gs.GiftError(f'{gift.code} covers {take:,} IQD. Choose how the other {rest:,} IQD is paid.')
    payer = f'{gift.to_name} · {gift.number}'[:100]
    rest_payer = (member.name if rest_method == 'credit' and member else 'Rest of the bill')[:100]
    return 'split', [(payer, 'gift', take, gift.code), (rest_payer, rest_method, rest, '')], takes


def gift_takes_for_split(allocated):
    """[(gift, amount)] for the split parts paid by gift card. Every code must have enough on it."""
    wanted, order = {}, []
    for payer, method, amount, code in allocated:
        if method != 'gift' or amount <= 0:
            continue
        if not code:
            raise gs.GiftError(f'Type the gift card code for {payer}.')
        gift = gs.for_pos(code)
        if gift.id not in wanted:
            order.append(gift)
        wanted[gift.id] = wanted.get(gift.id, 0) + int(amount)
    takes = []
    for gift in order:
        if wanted[gift.id] > int(gift.balance or 0):
            raise gs.GiftError(f'Only {int(gift.balance or 0):,} IQD is left on {gift.code}.')
        takes.append((gift, wanted[gift.id]))
    return takes


@pos_bp.route('/gift/lookup', methods=['POST'])
@login_required
def gift_lookup():
    """The cashier types a gift code: is it good, and how much is on it?"""
    if not gifts_on():
        return jsonify({'success': False, 'message': 'Gift cards are switched off.'}), 404
    data = request.get_json(silent=True) or request.form
    try:
        gift = gs.for_pos(data.get('code'))
    except gs.GiftError as exc:
        return jsonify({'success': False, 'message': str(exc)})
    return jsonify({'success': True, 'gift': gs.pos_info(gift)})


# ==================== FINISH SESSION AS DEBT ====================
@pos_bp.route('/session/<int:session_id>/finish-as-debt', methods=['POST'])
@login_required
def finish_session_as_debt(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    settings    = Settings.query.first()

    if session_obj.status != 'active':
        flash(_tr('الجلسة ليست نشطة!'), 'warning')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    name  = (request.form.get('name') or '').strip()
    phone = (request.form.get('phone') or '').strip() or None
    note  = (request.form.get('note') or '').strip() or None

    if not name:
        flash(_tr('الاسم مطلوب!'), 'danger')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))

    try:
        if session_obj.session_type == 'stadium':
            if not session_obj.end_time:
                session_obj.end_time = datetime.now()

            play_minutes, play_price = compute_play_time_and_price(session_obj, settings)
            if hasattr(session_obj, "play_time_minutes"):
                session_obj.play_time_minutes = play_minutes
            if hasattr(session_obj, "play_time_price"):
                session_obj.play_time_price = play_price
        else:
            session_obj.end_time = datetime.now()

        # A member who pays later still gets their member prices (no free hour on credit, no stamps).
        _, member_note = _apply_member_discount(session_obj, _session_member(session_obj), settings)
        if member_note:
            session_obj.discount_note = member_note[:200]
        session_obj.calculate_total()
        total_amount = int(session_obj.total_amount or 0)

        if total_amount <= 0:
            flash(_tr('لا يمكن تسجيل دين بمبلغ صفر!'), 'warning')
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))

        debt_note_parts = []
        if note:
            debt_note_parts.append(note)

        location_name = session_obj.get_location_name()
        debt_note_parts.append(f"جلسة POS #{session_obj.id} ({location_name})")

        items_list = []
        for order in session_obj.orders:
            for item in order.items:
                try:
                    pname = item.product.name_ku or item.product.name_ar or _tr("منتج")
                    items_list.append(f"{pname} x{item.quantity}")
                except Exception:
                    pass

        if items_list:
            debt_note_parts.append(" | ".join(items_list))

        final_note = " | ".join(debt_note_parts)

        for order in session_obj.orders:
            order.status = 'delivered'

        debt = ManualDebt(
            name=name,
            phone=phone,
            amount=total_amount,
            paid_amount=0,
            note=final_note,
            date=datetime.now().date(),
            status="open"
        )
        db.session.add(debt)

        session_obj.status         = 'paid'
        session_obj.payment_method = 'debt'

        db.session.commit()

        flash(_tr('تم تسجيل الدين بنجاح ✅ | المبلغ: {p0:,} IQD', p0=total_amount), 'success')
        return redirect(url_for('pos.index'))

    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ في تسجيل الدين: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('pos.session_detail', session_id=session_obj.id))


# ==================== CANCEL SESSION ====================
def money_on_bill(session_obj):
    """Why this bill holds money (so it must not be deleted), or None when it is safe to drop."""
    from app.models.gift_card import GiftUse
    from app.models.membership import CardTransaction, LoyaltyReward
    if session_obj.status != 'active':
        return 'it is already closed'
    if session_obj.payment_method or session_obj.payments:
        return 'it has a payment'
    if GiftUse.query.filter_by(pos_session_id=session_obj.id).first():
        return 'a gift card paid part of it'
    if CardTransaction.query.filter_by(pos_session_id=session_obj.id).first():
        return 'a membership card paid part of it'
    if LoyaltyReward.query.filter_by(pos_session_id=session_obj.id, status='used').first():
        return 'a free-hour reward was used on it'
    return None



@pos_bp.route('/session/<int:session_id>/cancel', methods=['POST'])
@login_required
def cancel_session(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    paid_why = money_on_bill(session_obj)
    if paid_why:
        # Deleting it would lose the payment record (and value taken from a gift or a card would
        # never go back). A paid bill is undone with a return, which settles each payment.
        flash(f'This bill cannot be cancelled: {paid_why}. Use a return on the invoice instead.', 'danger')
        if session_obj.status == 'active':
            return redirect(url_for('pos.session_detail', session_id=session_obj.id))
        if current_user.has_perm('can_view_reports'):
            return redirect(url_for('admin.invoice_detail', session_id=session_obj.id))
        return redirect(url_for('pos.archive'))

    for order in session_obj.orders:
        for item in order.items:
            try:
                product = item.product
                if product and product.stock is not None:
                    product.stock += int(item.quantity or 0)
            except Exception:
                pass
        db.session.delete(order)

    db.session.delete(session_obj)
    db.session.commit()

    flash(_tr('تم إلغاء الجلسة!'), 'info')
    return redirect(url_for('pos.index'))


# ==================== RECEIPT ====================
@pos_bp.route('/receipt/<int:session_id>')
@login_required
def receipt(session_id):
    session_obj = POSSession.query.get_or_404(session_id)
    settings    = Settings.query.first()

    all_items = []
    for order in session_obj.orders:
        all_items.extend(order.items)

    card = None
    if session_obj.member_id and session_obj.member:
        from app.services import membership_service as ms
        m = session_obj.member
        card = {'member': m, 'credit_paid': ms.pos_credit_paid(session_obj), 'balance': m.balance,
                'court': ms.court_progress(m), 'lounge': ms.lounge_progress(m),
                'free_hours': len(m.available_rewards('court_hour'))}

    gifts = [{'gift': g, 'paid': int(round(paid))} for g, paid in gs.pos_gifts(session_obj)]

    return render_template('pos/receipt.html', session=session_obj, items=all_items, settings=settings, card=card,
                           gifts=gifts)


# ==================== QUICK SALE ====================
@pos_bp.route('/quick-sale')
@login_required
def quick_sale():
    products   = Product.query.filter_by(is_active=True, show_in_pos=True).all()
    categories = Category.query.all()
    return render_template('pos/quick_sale.html', products=products, categories=categories,
                           members_enabled=members_on(), gifts_enabled=gifts_on())


@pos_bp.route('/quick-sale/checkout', methods=['POST'])
@login_required
def quick_checkout():
    from app.services import membership_service as ms
    from app.models.membership import Member
    payload        = request.json or {}
    items          = payload.get('items', [])
    payment_method = payload.get('payment_method', 'cash')
    discount_type  = payload.get('discount_type', 'pct')
    discount_value = float(payload.get('discount_value', 0) or 0)

    if not items:
        return jsonify({'success': False, 'message': _tr('السلة فارغة!')})

    member = None
    if payload.get('member_id') and members_on():
        member = db.session.get(Member, int(payload.get('member_id') or 0))
        if member is None:
            return jsonify({'success': False, 'message': 'Membership card not found.'}), 404
    if payment_method == 'credit' and member is None:
        return jsonify({'success': False, 'message': 'Attach a membership card to pay with card credit.'}), 400
    if payment_method == 'gift' and not gifts_on():
        return jsonify({'success': False, 'message': 'Gift cards are switched off.'}), 400
    if payment_method not in ('cash', 'card', 'credit', 'gift'):
        payment_method = 'cash'

    # ── stock check ──────────────────────────────────────────
    for it in items:
        product = Product.query.get(it.get('product_id'))
        if not product:
            continue
        qty = max(1, int(it.get('quantity', 1) or 1))
        if product.stock is not None and product.stock < qty:
            return jsonify({'success': False, 'message': _tr('المخزون غير كافي لـ {p0}! المتبقي: {p1}', p0=product.name_ku, p1=product.stock)}), 400

    # ── create session ────────────────────────────────────────
    session_obj = POSSession(
        session_type='takeaway',
        status='paid',
        payment_method=payment_method,
        start_time=datetime.now(),
        end_time=datetime.now(),
        member_id=member.id if member else None,
        customer_name=member.name if member else None,
        customer_phone=member.phone if member else None,
    )
    db.session.add(session_obj)
    db.session.flush()

    order = POSOrder(session_id=session_obj.id, status='delivered')
    db.session.add(order)
    db.session.flush()

    subtotal = 0
    stock_before = {}
    for it in items:
        product = Product.query.get(it.get('product_id'))
        if product:
            qty = max(1, int(it.get('quantity', 1) or 1))
            db.session.add(POSOrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=qty,
                price=product.price
            ))
            stock_before.setdefault(product.id, (product, product.stock))
            if product.stock is not None:
                product.stock -= qty
            subtotal += int(product.price or 0) * qty

    # ── discount calculation ──────────────────────────────────
    if discount_value > 0:
        if discount_type == 'pct':
            discount_amount = round(subtotal * discount_value / 100)
        else:
            discount_amount = round(discount_value)
        discount_amount = min(subtotal, int(discount_amount))
    else:
        discount_amount = 0

    # ── save discount fields ──────────────────────────────────
    if hasattr(session_obj, 'discount_type'):
        session_obj.discount_type = discount_type
    if hasattr(session_obj, 'discount_value'):
        session_obj.discount_value = discount_value
    if hasattr(session_obj, 'discount_amount'):
        session_obj.discount_amount = discount_amount
    # fallback: also store in manual_discount so receipt works before migration
    if hasattr(session_obj, 'manual_discount'):
        session_obj.manual_discount = discount_amount

    order.calculate_total()
    _, member_note = _apply_member_discount(session_obj, member, Settings.query.first())
    if member_note:
        session_obj.discount_note = member_note[:200]
    # ✅ calculate_total يطرح manual_discount أصلاً — لا نطرح الخصم مرة ثانية
    session_obj.calculate_total()

    credit_due = session_obj.total_amount if payment_method == 'credit' else 0
    if payment_method == 'gift':
        try:
            method, allocated, gift_takes = plan_gift_payment(
                session_obj.total_amount, payload.get('gift_code'), (payload.get('gift_rest_method') or '').strip(), member)
            session_obj.payment_method = method
            for payer, part_method, amount, _code in allocated:
                db.session.add(POSPayment(session_id=session_obj.id, payer=payer, method=part_method, amount=amount))
            credit_due = sum(a for _, m, a, _c in allocated if m == 'credit')
            if credit_due > 0:   # checked before the gift is touched
                ms.check_pos_credit(member, credit_due, (payload.get('card_pin') or '').strip())
            for gift, amount in gift_takes:
                gs.pos_take(gift, amount, session_obj, user_id=current_user.id)
        except gs.GiftError as exc:
            db.session.rollback()
            return jsonify({'success': False, 'message': str(exc), 'gift_error': True}), 400
        except ms.CardError as exc:
            db.session.rollback()
            return jsonify({'success': False, 'message': str(exc), 'card_error': True}), 400
    elif credit_due > 0:
        try:
            ms.check_pos_credit(member, credit_due, (payload.get('card_pin') or '').strip())
        except ms.CardError as exc:
            db.session.rollback()
            return jsonify({'success': False, 'message': str(exc), 'card_error': True}), 400
    if credit_due > 0:
        ms.spend(member, credit_due, note=f'POS bill #{session_obj.id} · {session_obj.get_location_name()}',
                 check_pin_now=False, pos_session_id=session_obj.id, user_id=current_user.id, commit=False)

    db.session.commit()
    _after_member_payment(session_obj, member)

    warnings = [w for w in (stock_dropped(p, b) for p, b in stock_before.values()) if w]
    return jsonify({'success': True, 'session_id': session_obj.id, 'total': session_obj.total_amount,
                    'stock_warnings': warnings})


@pos_bp.route('/quick-sale/debt', methods=['POST'])
@login_required
def quick_sale_debt():
    payload        = request.json or {}
    name           = (payload.get('name') or '').strip()
    phone          = (payload.get('phone') or '').strip() or None
    note           = (payload.get('note') or '').strip() or None
    items          = payload.get('items', [])
    discount_type  = payload.get('discount_type', 'pct')
    discount_value = float(payload.get('discount_value', 0) or 0)

    if not name:
        return jsonify({'success': False, 'message': _tr('الاسم مطلوب')}), 400
    if not items:
        return jsonify({'success': False, 'message': _tr('السلة فارغة!')}), 400

    # ── stock check ──────────────────────────────────────────
    for it in items:
        pid     = it.get('product_id')
        qty     = max(1, int(it.get('quantity') or 1))
        product = Product.query.get(pid)
        if not product:
            continue
        if product.stock is not None and product.stock < qty:
            return jsonify({'success': False, 'message': _tr('المخزون غير كافي لـ {p0}! المتبقي: {p1}', p0=product.name_ku, p1=product.stock)}), 400

    # ── build items & subtotal ────────────────────────────────
    subtotal = 0
    lines    = []
    debt_stock_before = {}

    for it in items:
        pid     = it.get('product_id')
        qty     = max(1, int(it.get('quantity') or 1))
        product = Product.query.get(pid)
        if not product:
            continue

        price     = int(product.price or 0)
        subtotal += price * qty
        lines.append(f"{product.name_ku} x{qty}")

        debt_stock_before.setdefault(product.id, (product, product.stock))
        if product.stock is not None:
            product.stock -= qty

    if subtotal <= 0:
        return jsonify({'success': False, 'message': _tr('لا يمكن تسجيل دين بمبلغ 0')}), 400

    # ── discount calculation ──────────────────────────────────
    if discount_value > 0:
        if discount_type == 'pct':
            discount_amount = round(subtotal * discount_value / 100)
        else:
            discount_amount = round(discount_value)
        discount_amount = min(subtotal, int(discount_amount))
    else:
        discount_amount = 0

    total = subtotal - discount_amount

    # ── build note ────────────────────────────────────────────
    items_text = " | ".join(lines)
    if discount_amount > 0:
        disc_label = f"{int(discount_value)}%" if discount_type == 'pct' else f"{discount_amount:,} IQD"
        items_text += _tr(' | خصم: {p0}', p0=disc_label)

    final_note = (note + " | " if note else "") + items_text if items_text else note

    # ── save debt ─────────────────────────────────────────────
    d = ManualDebt(
        name=name,
        phone=phone,
        amount=total,
        paid_amount=0,
        note=final_note,
        date=datetime.now().date(),
        status="open"
    )
    db.session.add(d)
    db.session.commit()

    warnings = [w for w in (stock_dropped(p, b) for p, b in debt_stock_before.values()) if w]
    return jsonify({'success': True, 'debt_id': d.id, 'total': total, 'stock_warnings': warnings})


# ==================== BARCODE SCAN ====================
@pos_bp.route('/scan-barcode', methods=['POST'])
@login_required
def scan_barcode():
    barcode = None
    if request.is_json:
        barcode = (request.json.get('barcode') or '').strip()
    else:
        barcode = (request.form.get('barcode') or '').strip()

    if not barcode:
        return jsonify({'success': False, 'message': _tr('الباركود فارغ! / Empty barcode')})

    product = Product.query.filter_by(barcode=barcode).first()

    if not product:
        try:
            product_id = int(barcode)
            product    = Product.query.get(product_id)
        except (ValueError, TypeError):
            product = None

    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود! الباركود: {p0}', p0=barcode)})

    return jsonify({
        'success': True,
        'product': {
            'id':      product.id,
            'name_ku': product.name_ku,
            'name_ar': product.name_ar,
            'name_en': product.name_en,
            'price':   float(product.price or 0),
            'image':   product.image or ''
        }
    })


# ==================== EXPORT TO EXCEL ====================
@pos_bp.route('/api/export-excel')
@login_required
@permission_required('can_view_reports')
def export_excel():
    period = request.args.get('period', 'today')
    today  = datetime.now().date()

    if period == 'today':
        start_date = datetime.combine(today, datetime.min.time())
    elif period == 'week':
        start_date = datetime.combine(today - timedelta(days=today.weekday()), datetime.min.time())
    elif period == 'month':
        start_date = datetime.combine(today.replace(day=1), datetime.min.time())
    else:
        start_date = datetime.combine(today, datetime.min.time())

    sessions = POSSession.query.filter(
        POSSession.created_at >= start_date,
        POSSession.status == 'paid'
    ).all()

    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', 'Type', 'Customer', 'Amount', 'Refunded', 'Exchanged',
                     'Net', 'Payment', 'Discount', 'Time'])

    for s in sessions:
        total_discount = (
            (getattr(s, "auto_discount",    0) or 0) +
            (getattr(s, "manual_discount",  0) or 0) +
            (getattr(s, "discount_amount",  0) or 0)
        )
        writer.writerow([
            s.id,
            s.session_type,
            s.customer_name or _tr('زائر'),
            s.total_amount or 0,
            s.get_refunded_total(),
            s.get_exchange_total(),
            s.get_net_total(),
            s.payment_method or 'cash',
            total_discount,
            format_clock(s.created_at, '%Y-%m-%d', plain=True)
        ])

    response = make_response(output.getvalue())
    response.headers['Content-Disposition'] = f'attachment; filename=alpago_reports_{period}_{today}.csv'
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    return response


# ==================== TABLE MANAGEMENT ====================

@pos_bp.route('/tables/manage')
@login_required
@permission_required('can_manage_stadiums')
def manage_tables():
    tables = Table.query.order_by(Table.id.asc()).all()
    return render_template('pos/manage_tables.html', tables=tables)


@pos_bp.route('/tables/add', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def add_table():
    name     = (request.form.get('name') or '').strip()
    capacity = request.form.get('capacity', 4)

    if not name:
        flash(_tr('اسم الطاولة مطلوب!'), 'danger')
        return redirect(url_for('pos.manage_tables'))

    existing = Table.query.filter_by(name=name).first()
    if existing:
        flash(_tr('يوجد طاولة باسم "{p0}" مسبقاً!', p0=name), 'warning')
        return redirect(url_for('pos.manage_tables'))

    try:
        capacity = int(capacity)
    except Exception:
        capacity = 4

    new_table = Table(name=name, capacity=capacity, is_active=True)
    db.session.add(new_table)
    db.session.commit()

    flash(_tr('تم إضافة "{p0}" بنجاح ✅', p0=name), 'success')
    return redirect(url_for('pos.manage_tables'))


@pos_bp.route('/tables/<int:table_id>/edit', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def edit_table(table_id):
    table    = Table.query.get_or_404(table_id)
    name     = (request.form.get('name') or '').strip()
    capacity = request.form.get('capacity', table.capacity)
    is_active = request.form.get('is_active') == '1'

    if not name:
        flash(_tr('اسم الطاولة مطلوب!'), 'danger')
        return redirect(url_for('pos.manage_tables'))

    existing = Table.query.filter(Table.name == name, Table.id != table_id).first()
    if existing:
        flash(_tr('يوجد طاولة باسم "{p0}" مسبقاً!', p0=name), 'warning')
        return redirect(url_for('pos.manage_tables'))

    try:
        capacity = int(capacity)
    except Exception:
        capacity = 4

    table.name      = name
    table.capacity  = capacity
    table.is_active = is_active
    db.session.commit()

    flash(_tr('تم تعديل الطاولة بنجاح ✅'), 'success')
    return redirect(url_for('pos.manage_tables'))


@pos_bp.route('/tables/<int:table_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def delete_table(table_id):
    table = Table.query.get_or_404(table_id)

    active_session = POSSession.query.filter_by(
        session_type='table',
        table_id=table_id,
        status='active'
    ).first()

    if active_session:
        flash(_tr('لا يمكن حذف "{p0}" - يوجد جلسة نشطة الآن!', p0=table.name), 'danger')
        return redirect(url_for('pos.manage_tables'))

    name = table.name
    db.session.delete(table)
    db.session.commit()

    flash(_tr('تم حذف "{p0}" بنجاح 🗑️', p0=name), 'success')
    return redirect(url_for('pos.manage_tables'))


@pos_bp.route('/tables/<int:table_id>/toggle', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def toggle_table(table_id):
    table            = Table.query.get_or_404(table_id)
    table.is_active  = not table.is_active
    db.session.commit()
    status = _tr('مفعّل') if table.is_active else _tr('مخفي')
    return jsonify({'success': True, 'is_active': table.is_active, 'message': f'{table.name} - {status}'})




# ==================== RECEIPTS ARCHIVE ====================
# Add this route to your existing pos.py file

@pos_bp.route('/archive')
@login_required
def archive():
    # Filters
    period       = request.args.get('period', 'today')
    session_type = request.args.get('session_type', 'all')
    payment      = request.args.get('payment', 'all')
    search       = (request.args.get('search') or '').strip()

    today = datetime.now().date()

    # Date range
    if period == 'today':
        start_date = datetime.combine(today, datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'yesterday':
        yesterday  = today - timedelta(days=1)
        start_date = datetime.combine(yesterday, datetime.min.time())
        end_date   = datetime.combine(yesterday, datetime.max.time())
    elif period == 'week':
        start_date = datetime.combine(today - timedelta(days=7), datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'month':
        start_date = datetime.combine(today.replace(day=1), datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'all':
        start_date = None
        end_date   = None
    else:
        start_date = datetime.combine(today, datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())

    # Base query — only paid sessions
    query = POSSession.query.filter(POSSession.status == 'paid')

    if start_date:
        query = query.filter(POSSession.created_at >= start_date)
    if end_date:
        query = query.filter(POSSession.created_at <= end_date)

    if session_type != 'all':
        query = query.filter(POSSession.session_type == session_type)

    if payment != 'all':
        query = query.filter(POSSession.payment_filter(payment))

    if search:
        query = query.filter(
            db.or_(
                POSSession.customer_name.ilike(f'%{search}%'),
                POSSession.customer_phone.ilike(f'%{search}%'),
            )
        )

    sessions = query.order_by(POSSession.created_at.desc()).all()

    # Summary stats — ✅ الصافي بعد الإرجاع والاستبدال
    total_revenue  = sum(s.get_net_total() for s in sessions)
    total_refunded = sum(s.get_refunded_total() for s in sessions)
    total_discount = sum(
        (getattr(s, 'auto_discount', 0) or 0) +
        (getattr(s, 'manual_discount', 0) or 0) +
        (getattr(s, 'discount_amount', 0) or 0)
        for s in sessions
    )
    count = len(sessions)

    return render_template(
        'pos/archive.html',
        sessions=sessions,
        total_revenue=total_revenue,
        total_refunded=total_refunded,
        total_discount=total_discount,
        count=count,
        period=period,
        session_type=session_type,
        payment=payment,
        search=search,
    )


# Membership cards at the counter: attach a card to a bill, sell cards, top up.
from app.routes import pos_members  # noqa: E402,F401
