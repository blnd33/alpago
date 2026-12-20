"""Lounge pre-order with a court booking (website).

Items come from categories marked "Can be pre-ordered with a booking" (Admin > Categories).
The order is a normal store Order (pickup) linked to the booking (Order.booking_id), so it shows
in Admin > Orders. Card bookings pay the drinks from the card too, and gift card bookings from the
gift; everyone else pays at the lounge. When the booking is cancelled, cancel_for_booking() cancels
the order, puts the stock back and returns any card credit or gift value it took.
"""
from app import db
from app.models.category import Category
from app.models.order import Order, OrderItem
from app.models.product import Product

MAX_LINES, MAX_QTY = 12, 10


class PreorderError(Exception):
    pass


def menu():
    """Products that can be pre-ordered, or [] when the feature is off."""
    from app.services import site_extras
    if not site_extras.flag('x_preorder_on'):
        return []
    try:
        return (Product.query.join(Category, Product.category_id == Category.id)
                .filter(Category.preorder.is_(True), Category.is_active.is_(True),
                        Product.is_active.is_(True), Product.show_in_pos.is_(True))
                .filter((Product.stock.is_(None)) | (Product.stock > 0))
                .order_by(Category.id, Product.name_en, Product.id).limit(40).all())
    except Exception:
        db.session.rollback()
        return []


def quote(raw_items, member=None, lang='en'):
    """Check the visitor's items. Returns (lines, subtotal, discount_pct, total); lines = [(product, qty)]."""
    if not raw_items:
        return [], 0, 0, 0
    allowed = {p.id: p for p in menu()}
    wanted = {}
    for row in list(raw_items)[:MAX_LINES]:
        try:
            pid, qty = int(row.get('id')), int(row.get('qty'))
        except (TypeError, ValueError, AttributeError):
            continue
        if qty <= 0:
            continue
        if pid not in allowed:
            raise PreorderError('ws_pre_err_item')
        wanted[pid] = min(MAX_QTY, wanted.get(pid, 0) + qty)
    lines = []
    for pid, qty in wanted.items():
        product = allowed[pid]
        if product.stock is not None and int(product.stock) < qty:
            raise PreorderError('ws_pre_err_stock|' + (product.get_name(lang) or '') + '|' + str(int(product.stock)))
        lines.append((product, qty))
    subtotal = sum(int(p.price or 0) * q for p, q in lines)
    pct = 0
    if member is not None and subtotal:
        from app.services import membership_service as ms
        pct = int(ms.lounge_discount(member)[0] or 0)
    total = int(round(subtotal * (1 - pct / 100)))
    return lines, subtotal, pct, total


def create(booking, lines, subtotal, pct, total, member=None, user_id=None, gift=None):
    """Save the order for this booking (one commit). Card bookings pay it from the card (PIN already
    checked); bookings paid by gift card pay it from the same gift."""
    if not lines:
        return None
    from app.utils.formatting import format_hour
    court = booking.stadium.name if getattr(booking, 'stadium', None) else ''
    when = format_hour(booking.start_time.hour) if booking.start_time else ''
    order = Order(customer_name=booking.customer_name, customer_phone=booking.customer_phone,
                  delivery_method='pickup', total_price=float(total), status='pending', booking_id=booking.id,
                  notes=f'Lounge pre-order with booking {booking.code}: ready at {when}'
                        f'{" · " + court if court else ""} on {booking.date.isoformat()}.',
                  payment_method='card_credit' if member is not None else ('gift' if gift is not None and total > 0 else None),
                  member_id=member.id if member is not None else None,
                  member_discount=float(subtotal - total) if member is not None else 0)
    db.session.add(order)
    db.session.flush()
    for product, qty in lines:
        db.session.add(OrderItem(order_id=order.id, product_id=product.id, quantity=qty, price=float(product.price or 0)))
        if product.stock is not None:
            product.stock = int(product.stock) - qty
    if member is not None and total > 0:
        from app.services import membership_service as ms
        ms.spend(member, total, f'Lounge pre-order with {booking.code}' + (f' (-{pct}% member discount)' if pct else ''),
                 check_pin_now=False, booking_id=booking.id, user_id=user_id, commit=False, order_id=order.id)
    elif gift is not None and total > 0:
        from app.services import gift_service as gs
        gs.pay_online(gift, total, f'Lounge pre-order #{order.id} with {booking.code}', order_id=order.id)
    db.session.commit()
    return order


def cancel_for_booking(booking, user_id=None):
    """The booking was cancelled: cancel its lounge pre-orders, put the stock back, return card credit."""
    if not booking or not booking.id:
        return 0
    orders = Order.query.filter(Order.booking_id == booking.id, Order.status != 'cancelled').all()
    if not orders:
        return 0
    from app.models.membership import Member
    from app.services import membership_service as ms
    for order in orders:
        if order.payment_method == 'gift':
            from app.services import gift_service as gs
            gs.give_back_online(order_id=order.id, reason=f'Lounge pre-order cancelled with {booking.code}', user_id=user_id)
        if order.payment_method == 'card_credit' and order.member_id:
            member = db.session.get(Member, order.member_id)
            held = ms.order_credit_paid(order.id)
            if member and held > 0:
                ms.post(member, 'refund', credit_change=held, note=f'Lounge pre-order #{order.id} cancelled with {booking.code}',
                        user_id=user_id, commit=False, order_id=order.id)
        for item in order.items:
            if item.product is not None and item.product.stock is not None:
                item.product.stock = int(item.product.stock) + int(item.quantity or 0)
        order.status = 'cancelled'
    db.session.commit()
    return len(orders)
