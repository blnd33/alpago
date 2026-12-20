from urllib.parse import quote

from flask import Blueprint, render_template, request, jsonify, session, flash, redirect, url_for, abort, current_app
from app import db
from app.models.product import Product
from app.models.category import Category
from app.models.order import Order, OrderItem
from app.utils.formatting import format_iqd
from app.utils.rate_limit import rate_limit
from app.services import site_extras

store_bp = Blueprint('store', __name__)

# Placeholder customer on orders sent from the bag to WhatsApp: the real name and number arrive in the chat.
WA_CUSTOMER = 'WhatsApp customer'
WA_PHONE = 'WhatsApp'


def _msg(key):
    """A store message in the visitor's language (editable in Admin > Website)."""
    from app.services import site_content
    from app.translations import get_translation
    lang = session.get('lang', 'en')
    return site_content.text(key, lang) or get_translation(key, lang)


def _delivery_fee():
    from app.services import site_content
    try:
        return max(0, int(site_content.opt('store_delivery_fee', '5000')))
    except (TypeError, ValueError):
        return 5000


def _wa_venue_number():
    """The venue's WhatsApp (Admin > Settings) as wa.me digits, or '' when none is set."""
    from app.services.lesson_service import wa_number
    s = current_app.current_settings()
    return wa_number((s.whatsapp or s.phone) if s else '')


def _wa_order_url(lines, order_id=None):
    """wa.me link to the venue with the order written out in the visitor's language.

    lines: [(product, quantity)]. Each product gets a link to its page so staff see exactly what was picked.
    Returns None when the venue has no WhatsApp number.
    """
    number = _wa_venue_number()
    if not number:
        return None
    lang = session.get('lang', 'en')
    parts = [_msg('ws_store_wa_hello'), '']
    total = 0
    for product, qty in lines:
        subtotal = product.price * qty
        total += subtotal
        parts.append(f'• {product.get_name(lang)} × {qty} — {format_iqd(subtotal, lang)}')
        parts.append(url_for('store.product_detail', product_id=product.id, _external=True))
    parts.append('')
    parts.append(f"{_msg('ws_total')}: {format_iqd(total, lang)}")
    if order_id:
        parts.append(f"{_msg('ws_order_number')}: #{order_id}")
    return f'https://wa.me/{number}?text={quote(chr(10).join(parts))}'


def _on_website():
    """Products the website may show: active, marked for the website, and not in a category hidden from it."""
    return Product.query.outerjoin(Category, Product.category_id == Category.id).filter(
        Product.is_active == True, Product.show_in_website == True,
        db.or_(Product.category_id == None, db.and_(Category.is_active == True, Category.show_on_website == True)))


# -----------------------------
# ✅ Notifications Hook (SAFE)
# -----------------------------
def safe_notify_admins(title: str, message: str = "", url: str = "", ntype: str = "order_created"):
    try:
        from app.services.notify import notify_admins
        notify_admins(title=title, message=message, url=url, ntype=ntype)
        return True
    except ImportError:
        print("ℹ️ Notification service not installed yet.")
        return False
    except Exception as e:
        print("❌ Notification error:", e)
        return False


# -----------------------------
# ✅ Helpers
# -----------------------------
def _get_cart():
    return session.get('cart', []) or []

def _save_cart(cart):
    session['cart'] = cart
    session.modified = True

def _cart_qty_for(cart, product_id):
    for it in cart:
        if it.get('product_id') == product_id:
            return int(it.get('quantity', 0) or 0)
    return 0

def _is_stock_limited(product: Product):
    # إذا عندك stock None اعتبره غير محدود (حسب منطقك الحالي)
    return hasattr(product, 'stock') and product.stock is not None

def _available_stock(product: Product):
    return int(product.stock or 0)

def _validate_cart_stock(cart_items):
    """
    ✅ يتأكد أن كل منتج في السلة:
    - موجود وفعال ويظهر بالموقع
    - والكمية المطلوبة <= stock (إذا كان stock محدود)
    يرجع (ok, message)
    """
    for item in cart_items:
        pid = item.get('product_id')
        qty = int(item.get('quantity', 1) or 1)
        qty = max(1, qty)

        product = Product.query.get(pid)
        if not product or not product.is_active or not product.show_in_website:
            return False, _msg('ws_store_err_unavailable')

        if _is_stock_limited(product):
            if _available_stock(product) < qty:
                pname = product.get_name(session.get('lang', 'en'))
                return False, _msg('ws_store_err_stock').replace('{name}', pname).replace('{n}', str(_available_stock(product)))

    return True, ""


# -----------------------------
# ✅ Store Products
# -----------------------------
@store_bp.route('/')
def products():
    """عرض المنتجات مع الفلترة حسب الفئة"""
    category_id = request.args.get('category', type=int)

    categories = Category.query.filter_by(is_active=True, show_on_website=True).all()
    query = _on_website()

    if category_id:
        query = query.filter(Product.category_id == category_id)

    products = query.order_by(Product.id.desc()).all()

    return render_template(
        'store/products.html',
        categories=categories,
        products=products,
        current_category=category_id
    )


@store_bp.route('/product/<int:product_id>')
def product_detail(product_id):
    """صفحة تفاصيل المنتج"""
    product = Product.query.get_or_404(product_id)

    if not product.is_active or not product.show_in_website:
        abort(404)

    if product.category and not (product.category.is_active and product.category.show_on_website):
        abort(404)

    related_products = _on_website().filter(
        Product.category_id == product.category_id,
        Product.id != product.id,
    ).limit(4).all()

    return render_template(
        'store/product_detail.html',
        product=product,
        related_products=related_products
    )


@store_bp.route('/cart')
def cart():
    """عرض السلة"""
    cart_items = _get_cart()
    products = []
    total = 0

    for item in cart_items:
        product = Product.query.get(item['product_id'])
        if product and product.is_active and product.show_in_website:
            qty = int(item['quantity'] or 1)
            qty = max(1, qty)
            subtotal = product.price * qty
            products.append({
                'product': product,
                'quantity': qty,
                'subtotal': subtotal
            })
            total += subtotal

    return render_template('store/cart.html', cart_items=products, total=total, subtotal=total)


# -----------------------------
# ✅ Cart APIs
# -----------------------------
@store_bp.route('/cart/add', methods=['POST'])
def add_to_cart():
    """إضافة منتج للسلة + تحقق مخزون"""
    data = request.json or {}
    product_id = data.get('product_id')
    quantity = int(data.get('quantity', 1) or 1)
    quantity = max(1, quantity)

    product = Product.query.get(product_id)
    if not product or not product.is_active or not product.show_in_website:
        return jsonify({'success': False, 'message': _msg('ws_store_err_unavailable')}), 404

    cart = _get_cart()
    existing_qty = _cart_qty_for(cart, product.id)
    new_qty = existing_qty + quantity

    # ✅ تحقق المخزون مع مجموع السلة
    if _is_stock_limited(product):
        if _available_stock(product) <= 0:
            return jsonify({'success': False, 'message': _msg('ws_store_sold_out')}), 400

        if _available_stock(product) < new_qty:
            pname = product.get_name(session.get('lang', 'en'))
            return jsonify({
                'success': False,
                'message': _msg('ws_store_err_stock').replace('{name}', pname).replace('{n}', str(_available_stock(product)))
            }), 400

    found = False
    for item in cart:
        if item['product_id'] == product.id:
            item['quantity'] = new_qty
            found = True
            break

    if not found:
        cart.append({'product_id': product.id, 'quantity': quantity})

    _save_cart(cart)

    total_items = sum(int(it.get('quantity', 0) or 0) for it in cart)
    return jsonify({'success': True, 'cart_count': len(cart), 'total_items': total_items})


@store_bp.route('/cart/remove', methods=['POST'])
def remove_from_cart():
    data = request.json or {}
    product_id = data.get('product_id')

    cart = _get_cart()
    cart = [item for item in cart if item['product_id'] != product_id]
    _save_cart(cart)

    return jsonify({'success': True, 'cart_count': len(cart)})


@store_bp.route('/cart/update', methods=['POST'])
def update_cart():
    """تعديل الكمية + تحقق المخزون"""
    data = request.json or {}
    product_id = data.get('product_id')
    change = data.get('change')
    quantity = data.get('quantity')

    cart = _get_cart()

    for item in cart:
        if item['product_id'] == product_id:
            if change is not None:
                new_qty = max(1, int(item['quantity'] or 1) + int(change))
            elif quantity is not None:
                new_qty = max(1, int(quantity))
            else:
                new_qty = max(1, int(item['quantity'] or 1))

            product = Product.query.get(product_id)
            if not product or not product.is_active or not product.show_in_website:
                return jsonify({'success': False, 'message': _msg('ws_store_err_unavailable')}), 404

            if _is_stock_limited(product):
                if _available_stock(product) < new_qty:
                    pname = product.get_name(session.get('lang', 'en'))
                    return jsonify({
                        'success': False,
                        'message': _msg('ws_store_err_stock').replace('{name}', pname).replace('{n}', str(_available_stock(product)))
                    }), 400

            item['quantity'] = new_qty
            break

    _save_cart(cart)

    total = 0
    for item in cart:
        product = Product.query.get(item['product_id'])
        if product and product.is_active and product.show_in_website:
            total += product.price * int(item['quantity'] or 1)

    return jsonify({'success': True, 'total': total})


@store_bp.route('/cart/clear', methods=['POST'])
def clear_cart():
    session['cart'] = []
    session.modified = True
    return jsonify({'success': True})


@store_bp.route('/cart/count')
def cart_count():
    cart = _get_cart()
    total_items = sum(int(item.get('quantity', 0) or 0) for item in cart)
    return jsonify({'count': len(cart), 'total_items': total_items})


# -----------------------------
# ✅ Checkout Pages
# -----------------------------
@store_bp.route('/checkout', methods=['GET', 'POST'])
def checkout():
    cart_items = _get_cart()
    if not cart_items:
        return render_template('store/checkout.html', cart_items=[], total=0, subtotal=0, delivery_fee=_delivery_fee(), gift_pay=site_extras.flag('x_gifts_on'))

    products = []
    total = 0

    for item in cart_items:
        product = Product.query.get(item['product_id'])
        if product and product.is_active and product.show_in_website:
            qty = max(1, int(item['quantity'] or 1))
            subtotal = product.price * qty
            products.append({
                'product': product,
                'quantity': qty,
                'subtotal': subtotal
            })
            total += subtotal

    return render_template('store/checkout.html', cart_items=products, total=total, subtotal=total, delivery_fee=_delivery_fee(), gift_pay=site_extras.flag('x_gifts_on'))


# -----------------------------
# ✅ API Order (AJAX)
# -----------------------------
@store_bp.route('/api/order', methods=['POST'])
def create_order_api():
    try:
        data = request.json or {}

        customer_name = (data.get('customer_name') or '').strip()
        customer_phone = (data.get('customer_phone') or '').strip()
        customer_email = (data.get('customer_email') or '').strip()

        delivery_method = (data.get('delivery_method') or data.get('deliveryMethod') or 'pickup').strip().lower()
        if delivery_method not in ['pickup', 'delivery']:
            delivery_method = 'pickup'

        address = (data.get('address') or '').strip()
        area = (data.get('area') or '').strip()
        notes = data.get('notes', '')

        cart_items = data.get('items', []) or _get_cart()

        if not cart_items:
            return jsonify({'success': False, 'message': _msg('ws_cart_empty')}), 400

        if not customer_name or not customer_phone:
            return jsonify({'success': False, 'message': _msg('ws_store_err_contact')}), 400

        if delivery_method == 'delivery' and (not address or not area):
            return jsonify({'success': False, 'message': _msg('ws_store_err_address')}), 400

        # ✅ توحيد شكل العناصر (id / product_id)
        normalized_cart = []
        for item in cart_items:
            pid = item.get('id') or item.get('product_id')
            qty = int(item.get('quantity', 1) or 1)
            qty = max(1, qty)
            normalized_cart.append({'product_id': pid, 'quantity': qty})

        # ✅ تحقق المخزون قبل أي شيء
        ok, msg = _validate_cart_stock(normalized_cart)
        if not ok:
            return jsonify({'success': False, 'message': msg}), 400

        subtotal = 0
        items_list = []
        order_items_data = []

        for item in normalized_cart:
            product_id = item['product_id']
            quantity = item['quantity']

            product = Product.query.get(product_id)
            if product and product.is_active and product.show_in_website:
                item_subtotal = product.price * quantity
                subtotal += item_subtotal

                pname = product.get_name('ku') if hasattr(product, 'get_name') else getattr(product, 'name_ku', 'منتج')
                items_list.append(f"{pname} x{quantity}")

                order_items_data.append({
                    'product': product,
                    'quantity': quantity,
                    'price': product.price
                })

        if not order_items_data:
            return jsonify({'success': False, 'message': _msg('ws_store_err_unavailable')}), 400

        delivery_fee = _delivery_fee() if delivery_method == 'delivery' else 0
        total_price = subtotal + delivery_fee

        order = Order(
            customer_name=customer_name,
            customer_phone=customer_phone,
            customer_email=customer_email,
            delivery_method=delivery_method,
            area=area if delivery_method == 'delivery' else None,
            address=address if delivery_method == 'delivery' else None,
            notes=notes,
            total_price=total_price,
            status='pending'
        )

        db.session.add(order)
        db.session.flush()

        # ✅ إنشاء العناصر + خصم المخزون (بعد التحقق)
        for item_data in order_items_data:
            product = item_data['product']
            qty = item_data['quantity']

            db.session.add(OrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=qty,
                price=item_data['price']
            ))

            if _is_stock_limited(product):
                # حماية إضافية (حتى لو صار طلبين بنفس اللحظة)
                if _available_stock(product) < qty:
                    db.session.rollback()
                    pname = product.get_name(session.get('lang', 'en'))
                    return jsonify({'success': False, 'message': _msg('ws_store_err_stock').replace('{name}', pname).replace('{n}', str(_available_stock(product)))}), 400
                product.stock = _available_stock(product) - qty

        db.session.commit()

        safe_notify_admins(
            title="New store order 🛒",
            message=f"Order #{order.id} pending | {customer_name} | {customer_phone} | Items: " + " | ".join(items_list),
            url=f"/admin/orders?highlight={order.id}",
            ntype="order_created"
        )

        session['cart'] = []
        session['last_order'] = order.id
        session.modified = True

        return jsonify({'success': True, 'message': _msg('ws_order_title'), 'order_id': order.id,
                        'redirect': url_for('store.order_success', order_id=order.id)})

    except Exception as e:
        db.session.rollback()
        print(f"Order error: {e}")
        return jsonify({'success': False, 'message': _msg('ws_store_err_generic')}), 500


# -----------------------------
# ✅ Place Order (FORM)
# -----------------------------
@store_bp.route('/place-order', methods=['POST'])
def place_order():
    cart = _get_cart()
    if not cart:
        flash(_msg('ws_cart_empty'), 'error')
        return redirect(url_for('store.cart'))

    try:
        customer_name = (request.form.get('customer_name') or '').strip()
        customer_phone = (request.form.get('customer_phone') or '').strip()
        customer_email = (request.form.get('customer_email') or '').strip()

        delivery_method = (request.form.get('delivery_method') or 'pickup').strip().lower()
        if delivery_method not in ['pickup', 'delivery']:
            delivery_method = 'pickup'

        address = (request.form.get('address') or '').strip()
        area = (request.form.get('area') or '').strip()
        notes = request.form.get('notes', '')

        if not customer_name or not customer_phone:
            flash(_msg('ws_store_err_contact'), 'error')
            return redirect(url_for('store.checkout'))

        if delivery_method == 'delivery' and (not address or not area):
            flash(_msg('ws_store_err_address'), 'error')
            return redirect(url_for('store.checkout'))

        # ✅ تحقق مخزون قبل إنشاء الطلب
        ok, msg = _validate_cart_stock(cart)
        if not ok:
            flash(msg, 'error')
            return redirect(url_for('store.cart'))

        subtotal = 0
        items_list = []
        items_for_create = []

        for item in cart:
            product = Product.query.get(item['product_id'])
            if product and product.is_active and product.show_in_website:
                qty = max(1, int(item['quantity'] or 1))
                subtotal += product.price * qty
                pname = product.get_name('ku') if hasattr(product, 'get_name') else getattr(product, 'name_ku', 'منتج')
                items_list.append(f"{pname} x{qty}")
                items_for_create.append((product, qty))

        delivery_fee = _delivery_fee() if delivery_method == 'delivery' else 0

        # Paying with the membership card: card number + PIN, member discount on the items (not on delivery)
        member, member_discount, pct = None, 0, 0
        if request.form.get('payment') == 'card':
            from app.services import membership_service as ms
            from app.services.card_auth import check_card
            member, err = check_card(request.form.get('card_number'), request.form.get('card_pin'), request.remote_addr)
            if err:
                flash(_msg(err), 'error')
                return redirect(url_for('store.checkout'))
            pct = ms.lounge_discount(member)[0]
            member_discount = int(round(subtotal * pct / 100))
            need = subtotal - member_discount + delivery_fee
            if need > float(member.balance or 0) + 0.005:
                flash(_msg('ws_card_err_credit').replace('{balance}', f"{int(member.balance or 0):,} IQD")
                      .replace('{total}', f"{int(need):,} IQD"), 'error')
                return redirect(url_for('store.checkout'))

        # Paying with a gift card: the code, and the gift must cover the whole order (delivery too)
        gift = None
        if request.form.get('payment') == 'gift':
            from app.services import gift_service as gs
            gift, err = gs.check_online(request.form.get('gift_code'), request.remote_addr)
            if err:
                flash(_msg(err), 'error')
                return redirect(url_for('store.checkout'))
            if subtotal + delivery_fee > float(gift.balance or 0) + 0.005:
                flash(_msg('ws_gift_err_short').replace('{balance}', f"{int(gift.balance or 0):,} IQD")
                      .replace('{total}', f"{int(subtotal + delivery_fee):,} IQD"), 'error')
                return redirect(url_for('store.checkout'))

        total_price = subtotal - member_discount + delivery_fee

        order = Order(
            customer_name=customer_name,
            customer_phone=customer_phone,
            customer_email=customer_email,
            delivery_method=delivery_method,
            area=area if delivery_method == 'delivery' else None,
            address=address if delivery_method == 'delivery' else None,
            notes=notes,
            total_price=total_price,
            status='pending',
            payment_method='card_credit' if member else ('gift' if gift is not None else None),
            member_id=member.id if member else None,
            member_discount=member_discount,
        )

        db.session.add(order)
        db.session.flush()

        for product, qty in items_for_create:
            db.session.add(OrderItem(
                order_id=order.id,
                product_id=product.id,
                quantity=qty,
                price=product.price
            ))

            if _is_stock_limited(product):
                if _available_stock(product) < qty:
                    db.session.rollback()
                    pname = product.get_name(session.get('lang', 'en'))
                    flash(_msg('ws_store_err_stock').replace('{name}', pname).replace('{n}', str(_available_stock(product))), 'error')
                    return redirect(url_for('store.cart'))
                product.stock = _available_stock(product) - qty

        if member:
            # taken in the same commit as the order: both happen or neither does
            ms.spend(member, total_price, f'Store order #{order.id}' + (f' (-{pct}% member discount)' if pct else ''),
                     check_pin_now=False, commit=False, order_id=order.id)
        if gift is not None and total_price > 0:
            try:   # taken in the same commit as the order: both happen or neither does
                gs.pay_online(gift, total_price, f'Store order #{order.id}', order_id=order.id)
            except gs.GiftError:
                db.session.rollback()
                flash(_msg('ws_gift_err_short').replace('{balance}', f"{int(gift.balance or 0):,} IQD")
                      .replace('{total}', f"{int(total_price):,} IQD"), 'error')
                return redirect(url_for('store.checkout'))
        db.session.commit()

        safe_notify_admins(
            title="New store order 🛒",
            message=f"Order #{order.id} pending | {customer_name} | {customer_phone} | Items: " + " | ".join(items_list),
            url=f"/admin/orders?highlight={order.id}",
            ntype="order_created"
        )

        session['cart'] = []
        session.modified = True

        session['last_order'] = order.id
        return redirect(url_for('store.order_success', order_id=order.id))

    except Exception as e:
        db.session.rollback()
        print(f'Order error: {e}')
        flash(_msg('ws_store_err_generic'), 'error')
        return redirect(url_for('store.checkout'))


# -----------------------------
# WhatsApp ordering
# -----------------------------
@store_bp.route('/whatsapp/product/<int:product_id>')
def whatsapp_product(product_id):
    """'Order on WhatsApp' on a product: straight to the venue's chat with this item. Nothing is saved."""
    product = _on_website().filter(Product.id == product_id).first_or_404()
    qty = max(1, min(request.args.get('qty', 1, type=int) or 1, 99))
    if _is_stock_limited(product):
        qty = min(qty, max(1, _available_stock(product)))
    url = _wa_order_url([(product, qty)])
    return redirect(url or url_for('store.product_detail', product_id=product.id))


@store_bp.route('/whatsapp/order', methods=['POST'])
@rate_limit(limit=5, per_seconds=600, scope='store_wa_order')
def whatsapp_order():
    """'Order on WhatsApp' in the bag: save the order for Admin > Orders, then hand it to WhatsApp.

    The customer's name, number and pickup or delivery are agreed in the chat; cancelling the order in
    Admin > Orders puts the stock back if the message is never sent.
    """
    cart = _get_cart()
    if not cart:
        flash(_msg('ws_cart_empty'), 'error')
        return redirect(url_for('store.cart'))
    if not _wa_venue_number():
        return redirect(url_for('store.checkout'))

    ok, msg = _validate_cart_stock(cart)
    if not ok:
        flash(msg, 'error')
        return redirect(url_for('store.cart'))

    lines = []
    for item in cart:
        product = Product.query.get(item.get('product_id'))
        if product and product.is_active and product.show_in_website:
            lines.append((product, max(1, int(item.get('quantity') or 1))))
    if not lines:
        flash(_msg('ws_store_err_unavailable'), 'error')
        return redirect(url_for('store.cart'))

    try:
        order = Order(customer_name=WA_CUSTOMER, customer_phone=WA_PHONE, delivery_method='pickup',
                      notes='Ordered on WhatsApp from the website. The customer\'s name, number and '
                            'pickup or delivery are in the WhatsApp chat.',
                      total_price=sum(p.price * q for p, q in lines), status='pending')
        db.session.add(order)
        db.session.flush()
        for product, qty in lines:
            db.session.add(OrderItem(order_id=order.id, product_id=product.id, quantity=qty, price=product.price))
            if _is_stock_limited(product):
                product.stock = _available_stock(product) - qty
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print(f'WhatsApp order error: {e}')
        flash(_msg('ws_store_err_generic'), 'error')
        return redirect(url_for('store.cart'))

    safe_notify_admins(
        title="New WhatsApp order 🛒",
        message=f"Order #{order.id} pending | sent to WhatsApp | Items: "
                + " | ".join(f"{p.get_name('ku')} x{q}" for p, q in lines),
        url=f"/admin/orders?highlight={order.id}",
        ntype="order_created"
    )

    session['cart'] = []
    session['last_order'] = order.id
    session['wa_order'] = order.id
    session.modified = True
    return redirect(url_for('store.order_success', order_id=order.id))


@store_bp.route('/order-success/<int:order_id>')
def order_success(order_id):
    # Only the visitor who placed the order may see it (it shows their name and phone).
    if session.get('last_order') != order_id:
        abort(404)
    order = Order.query.get_or_404(order_id)
    wa_url = None
    if session.get('wa_order') == order_id:
        wa_url = _wa_order_url([(it.product, int(it.quantity or 1)) for it in order.items if it.product], order.id)
    from app.services import gift_service as gs
    gift_paid = gs.online_paid(order_id=order.id) if order.payment_method == 'gift' else []
    return render_template('store/order_success.html', order=order, delivery_fee=_delivery_fee(), wa_url=wa_url,
                           gift_paid=gift_paid)