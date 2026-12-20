# app/services/return_service.py
"""
منطق الإرجاع والاستبدال للفواتير (جلسات POS المدفوعة).

القاعدة الأساسية:
    total_amount  = مبلغ الفاتورة الأصلي وقت الدفع (لا يتغير أبداً)
    net_total     = total_amount - مجموع الإرجاع + مجموع الاستبدال
                    => وهو المبلغ المستخدم في التقارير ولوحة التحكم

مثال المستخدم:
    5 منتجات × 5,000 = 25,000
    إرجاع 3 منتجات   = -15,000
    الصافي النهائي   = 10,000
"""

from datetime import datetime

from app import db
from app.models.product import Product
from app.models.pos_order import POSOrder, POSOrderItem
from app.models.pos_return import POSReturn, POSReturnItem
from app.models.manual_debt import ManualDebt


class ReturnError(Exception):
    """خطأ في عملية الإرجاع — الرسالة تُعرض للمستخدم مباشرة."""
    pass


def _money(value):
    """كل المبالغ بالدينار العراقي — أعداد صحيحة."""
    try:
        return int(round(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def _settle_on_card(session_obj, amount, pos_return, user_id=None, undo=False):
    """Refund (amount > 0) to, or charge (amount < 0) from, the card attached to the bill."""
    from app.services import membership_service as ms
    if not session_obj.member_id:
        raise ReturnError('This invoice has no membership card to settle on. Choose cash or card.')
    label = 'Return undone' if undo else ('Return' if amount > 0 else 'Exchange')
    try:
        ms.refund_pos_credit(session_obj, _money(amount), note=f'{label} on POS bill #{session_obj.id}',
                             user_id=user_id, commit=False)
    except ms.CardError as exc:
        raise ReturnError(str(exc))


def _settle_on_gift(session_obj, amount, user_id=None, undo=False):
    """Refund (amount > 0) to, or charge (amount < 0) from, the gift card(s) that paid the bill."""
    from app.services import gift_service as gs
    label = 'Return undone' if undo else ('Return' if amount > 0 else 'Exchange')
    try:
        gs.settle_pos_return(session_obj, _money(amount), note=f'{label} on POS bill #{session_obj.id}', user_id=user_id)
    except gs.GiftError as exc:
        raise ReturnError(str(exc))


def find_session_debt(session_obj):
    """
    إيجاد الدين المرتبط بجلسة POS (عند الدفع بالآجل).
    الملاحظة تُكتب بصيغة: "جلسة POS #12 (اسم الموقع)"
    """
    try:
        pattern = f'%جلسة POS #{session_obj.id} (%'
        return (ManualDebt.query
                .filter(ManualDebt.note.like(pattern))
                .order_by(ManualDebt.id.desc())
                .first())
    except Exception:
        return None


def _collect_return_lines(session_obj, requested, mode):
    """
    تحويل الطلب إلى أسطر إرجاع مُتحقَّق منها.
    requested: [{'order_item_id': int, 'quantity': int}]
    """
    lines_by_id = {l['item'].id: l for l in session_obj.get_return_lines()}

    if mode == 'full':
        requested = [
            {'order_item_id': item_id, 'quantity': line['remaining_qty']}
            for item_id, line in lines_by_id.items()
            if line['remaining_qty'] > 0
        ]

    collected = []
    for req in (requested or []):
        try:
            item_id = int(req.get('order_item_id'))
            qty = int(req.get('quantity') or 0)
        except (TypeError, ValueError):
            continue

        if qty <= 0:
            continue

        line = lines_by_id.get(item_id)
        if not line:
            raise ReturnError(f'السطر #{item_id} لا ينتمي لهذه الفاتورة!')

        if qty > line['remaining_qty']:
            name = line['product'].name_ku if line['product'] else f'#{item_id}'
            raise ReturnError(
                f'الكمية المطلوب إرجاعها من "{name}" أكبر من المتبقي '
                f'({qty} > {line["remaining_qty"]})!'
            )

        collected.append({'line': line, 'quantity': qty})

    return collected, lines_by_id


def _collect_exchange_lines(requested):
    """
    تحويل منتجات الاستبدال إلى أسطر مُتحقَّق منها (مع فحص المخزون).
    requested: [{'product_id': int, 'quantity': int}]
    """
    collected = []
    for req in (requested or []):
        try:
            product_id = int(req.get('product_id'))
            qty = int(req.get('quantity') or 0)
        except (TypeError, ValueError):
            continue

        if qty <= 0:
            continue

        product = Product.query.get(product_id)
        if not product:
            raise ReturnError(f'المنتج #{product_id} غير موجود!')

        if product.stock is not None and product.stock < qty:
            raise ReturnError(
                f'المخزون غير كافي لـ "{product.name_ku}"! المتبقي: {product.stock}'
            )

        collected.append({'product': product, 'quantity': qty})

    return collected


def process_invoice_return(session_obj, return_items=None, exchange_items=None,
                           mode='partial', restock=True, reason=None,
                           refund_method=None, user_id=None,
                           return_play_time=False):
    """
    تنفيذ عملية إرجاع / استبدال على فاتورة.

    return_items     : [{'order_item_id': int, 'quantity': int}]
    exchange_items   : [{'product_id': int, 'quantity': int}]
    mode             : 'partial' | 'full'
    restock          : إرجاع المنتجات للمخزون
    return_play_time : إرجاع وقت اللعب (للملاعب) — يُرجع مرة واحدة فقط

    ترجع: (POSReturn, warnings:list[str])
    ترفع: ReturnError عند أي خطأ في التحقق.
    """
    warnings = []

    if session_obj.status != 'paid':
        raise ReturnError('لا يمكن الإرجاع إلا من فاتورة مدفوعة!')

    collected_returns, lines_by_id = _collect_return_lines(session_obj, return_items, mode)
    collected_exchanges = _collect_exchange_lines(exchange_items)

    # ── وقت اللعب ───────────────────────────────────────────────────
    play_gross = 0
    if mode == 'full':
        # "إرجاع الكل" يشمل وقت اللعب أيضاً إن كان متاحاً
        return_play_time = return_play_time or session_obj.can_return_play_time()

    if return_play_time:
        if session_obj.is_play_time_returned():
            raise ReturnError('وقت اللعب مُرجع مسبقاً في هذه الفاتورة!')
        play_gross = _money(session_obj.play_time_price)
        if play_gross <= 0:
            raise ReturnError('لا يوجد وقت لعب في هذه الفاتورة لإرجاعه!')

    if not collected_returns and not collected_exchanges and not return_play_time:
        raise ReturnError('لم يتم اختيار أي منتج أو وقت لعب للإرجاع أو الاستبدال!')

    # ── 1) قيمة ما يُرجع قبل الخصم ──────────────────────────────────
    items_gross = sum(line['line']['price'] * line['quantity'] for line in collected_returns)
    items_gross = _money(items_gross)

    # ── 2) توزيع خصم الفاتورة على ما يُرجع ──────────────────────────
    factor = session_obj.get_discount_factor()
    play_refund = _money(play_gross * factor)
    refund_amount = _money(items_gross * factor) + play_refund

    # الصافي الحالي قبل هذه العملية
    current_net = _money(session_obj.get_net_total())
    refund_amount = min(refund_amount, current_net)

    # ── 3) تصفير دقيق عند إرجاع كل شيء ──────────────────────────────
    # يمنع فروقات التقريب عندما يُرجع الزبون الفاتورة كاملة.
    returned_now = {line['line']['item'].id: line['quantity'] for line in collected_returns}
    remaining_after = sum(
        max(0, line['remaining_qty'] - returned_now.get(item_id, 0))
        for item_id, line in lines_by_id.items()
    )
    play_left_after = 0 if return_play_time else _money(session_obj.get_returnable_play_price())

    everything_returned = (
        remaining_after == 0
        and play_left_after <= 0
        and not collected_exchanges
        and (collected_returns or return_play_time)
    )
    if everything_returned:
        refund_amount = current_net

    # الجزء الخاص بوقت اللعب لا يتجاوز إجمالي المبلغ المُرد
    play_refund = min(play_refund, refund_amount)

    # ── 4) إنشاء طلب الاستبدال (المنتجات الجديدة) ───────────────────
    exchange_order = None
    exchange_amount = 0

    if collected_exchanges:
        exchange_order = POSOrder(
            session_id=session_obj.id,
            status='delivered',
            notes='منتجات استبدال',
            created_at=datetime.now()
        )
        db.session.add(exchange_order)
        db.session.flush()

        for ex in collected_exchanges:
            product = ex['product']
            qty = ex['quantity']
            unit_price = _money(product.price)

            db.session.add(POSOrderItem(
                order_id=exchange_order.id,
                product_id=product.id,
                quantity=qty,
                price=unit_price
            ))

            if product.stock is not None:
                product.stock -= qty

            exchange_amount += unit_price * qty

        exchange_amount = _money(exchange_amount)
        exchange_order.calculate_total()

    # ── 5) إرجاع المنتجات للمخزون ───────────────────────────────────
    if restock:
        for line in collected_returns:
            product = line['line']['product']
            if product and product.stock is not None:
                product.stock += line['quantity']

    # ── 6) حفظ مستند الإرجاع ────────────────────────────────────────
    balance = refund_amount - exchange_amount

    if collected_exchanges:
        return_type = 'exchange'
    elif everything_returned or mode == 'full':
        return_type = 'full'
    else:
        return_type = 'partial'

    pos_return = POSReturn(
        session_id=session_obj.id,
        return_type=return_type,
        items_gross=items_gross,
        refund_amount=refund_amount,
        play_refund=play_refund,
        play_returned=bool(return_play_time),
        exchange_amount=exchange_amount,
        balance=balance,
        refund_method=(refund_method or session_obj.payment_method or 'cash'),
        restocked=bool(restock),
        exchange_order_id=exchange_order.id if exchange_order else None,
        reason=(reason or None),
        user_id=user_id,
        created_at=datetime.now()
    )
    db.session.add(pos_return)
    db.session.flush()

    for line in collected_returns:
        item = line['line']['item']
        db.session.add(POSReturnItem(
            return_id=pos_return.id,
            order_item_id=item.id,
            product_id=item.product_id,
            quantity=line['quantity'],
            price=line['line']['price']
        ))

    # ── 6b) Settled on the membership card: credit goes back on (or comes off) the card ──
    if pos_return.refund_method == 'credit' and balance != 0:
        _settle_on_card(session_obj, balance, pos_return, user_id)
    elif pos_return.refund_method == 'gift' and balance != 0:
        _settle_on_gift(session_obj, balance, user_id)

    # ── 7) تعديل الدين إذا كانت الفاتورة آجلة ───────────────────────
    if (session_obj.payment_method or '') == 'debt' and balance != 0:
        debt = find_session_debt(session_obj)
        if debt:
            new_amount = _money(debt.amount) - _money(balance)
            new_amount = max(_money(debt.paid_amount), new_amount)
            debt.amount = new_amount
            debt.status = 'paid' if new_amount <= _money(debt.paid_amount) else 'open'
            warnings.append(f'تم تعديل الدين المرتبط #{debt.id} إلى {new_amount:,} IQD')
        else:
            warnings.append(
                'الفاتورة آجلة لكن لم يتم العثور على سجل الدين المرتبط — '
                'الرجاء تعديل الدين يدوياً من صفحة التقارير.'
            )

    db.session.commit()

    return pos_return, warnings


def revert_invoice_return(pos_return):
    """
    التراجع عن عملية إرجاع (في حال الخطأ).
    يعيد المخزون إلى ما كان عليه ويحذف مستند الإرجاع.
    """
    session_obj = pos_return.session
    if not session_obj:
        raise ReturnError('الفاتورة غير موجودة!')

    # سحب المنتجات المرجعة من المخزون مرة أخرى
    if pos_return.restocked:
        for item in (pos_return.items or []):
            product = item.product
            if product and product.stock is not None:
                product.stock -= int(item.quantity or 0)

    # إرجاع منتجات الاستبدال إلى المخزون وحذف طلبها
    exchange_order = pos_return.exchange_order
    if exchange_order:
        for item in (exchange_order.items or []):
            product = item.product
            if product and product.stock is not None:
                product.stock += int(item.quantity or 0)

    # Undo a card settlement
    if pos_return.refund_method == 'credit' and _money(pos_return.balance) != 0:
        _settle_on_card(session_obj, -_money(pos_return.balance), pos_return, pos_return.user_id, undo=True)
    elif pos_return.refund_method == 'gift' and _money(pos_return.balance) != 0:
        _settle_on_gift(session_obj, -_money(pos_return.balance), pos_return.user_id, undo=True)

    # عكس أثر الدين
    if (session_obj.payment_method or '') == 'debt' and _money(pos_return.balance) != 0:
        debt = find_session_debt(session_obj)
        if debt:
            debt.amount = _money(debt.amount) + _money(pos_return.balance)
            debt.status = 'paid' if _money(debt.amount) <= _money(debt.paid_amount) else 'open'

    pos_return.exchange_order_id = None
    db.session.delete(pos_return)
    if exchange_order:
        db.session.delete(exchange_order)

    db.session.commit()
