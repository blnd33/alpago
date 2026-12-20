from app import db
from datetime import datetime


class POSSession(db.Model):
    __tablename__ = 'pos_session'

    id = db.Column(db.Integer, primary_key=True)

    session_type = db.Column(db.String(20), nullable=False)

    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=True)
    table_id = db.Column(db.Integer, db.ForeignKey('table.id'), nullable=True)
    gaming_station_id = db.Column(db.Integer, db.ForeignKey('gaming_station.id'), nullable=True)

    customer_name = db.Column(db.String(100))
    customer_phone = db.Column(db.String(20))

    start_time = db.Column(db.DateTime, default=datetime.now)
    end_time = db.Column(db.DateTime, nullable=True)

    # وقت اللعب
    play_time_minutes = db.Column(db.Integer, default=0)
    play_time_price = db.Column(db.Float, default=0)

    # الخصومات
    auto_discount = db.Column(db.Float, default=0)
    manual_discount = db.Column(db.Float, default=0)
    discount_note = db.Column(db.String(200))

    # Membership card attached to the bill: member discounts / free-hour reward,
    # and a court booking already paid online with card credit.
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='SET NULL'), nullable=True, index=True)
    member_discount = db.Column(db.Float, default=0, server_default='0')
    prepaid_booking_id = db.Column(db.Integer, db.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True)

    status = db.Column(db.String(20), default='active')
    payment_method = db.Column(db.String(20))
    total_amount = db.Column(db.Float, default=0)

    notes = db.Column(db.Text)

    created_at = db.Column(db.DateTime, default=datetime.now)

    stadium = db.relationship('Stadium', backref='pos_sessions')
    table = db.relationship('Table', backref='pos_sessions')
    gaming_station = db.relationship('GamingStation', backref='pos_sessions')
    orders = db.relationship('POSOrder', backref='session', lazy=True, cascade='all, delete-orphan')
    member = db.relationship('Member', foreign_keys=[member_id])
    prepaid_booking = db.relationship('Booking', foreign_keys=[prepaid_booking_id])

    def __repr__(self):
        return f'<POSSession {self.id} - {self.session_type}>'

    def get_location_name(self):
        if self.session_type == 'stadium' and self.stadium:
            return self.stadium.name
        elif self.session_type == 'table' and self.table:
            return self.table.name
        elif self.session_type == 'gaming' and self.gaming_station:
            return self.gaming_station.name
        return 'بيع سريع'

    def get_orders_total(self):
        total = 0
        for order in self.orders:
            total += order.total_price
        return total

    def calculate_total(self):
        orders_total = self.get_orders_total()
        subtotal = self.play_time_price + orders_total
        total_discount = (self.auto_discount or 0) + (self.manual_discount or 0) + (self.member_discount or 0)
        self.total_amount = max(0, subtotal - total_discount)
        return self.total_amount

    # ==================================================================
    # RETURNS / EXCHANGES  (الإرجاع والاستبدال)
    # ==================================================================
    # ملاحظة مهمة:
    # total_amount يبقى دائماً مبلغ الفاتورة الأصلي وقت الدفع.
    # صافي الفاتورة بعد الإرجاع/الاستبدال = get_net_total()
    # وهو المبلغ الذي يجب استخدامه في التقارير.

    def get_returns(self):
        return list(getattr(self, 'returns', None) or [])

    @property
    def has_returns(self):
        return len(self.get_returns()) > 0

    def get_discount_total(self):
        return float(self.auto_discount or 0) + float(self.manual_discount or 0) + float(self.member_discount or 0)

    def get_original_subtotal(self):
        """
        مجموع الفاتورة قبل الخصم وقت الدفع.
        يُشتق من total_amount حتى لا يتأثر بمنتجات الاستبدال المضافة لاحقاً.
        """
        return float(self.total_amount or 0) + self.get_discount_total()

    def get_discount_factor(self):
        """
        نسبة الصافي إلى الإجمالي، لتوزيع الخصم على المنتجات المرجعة بالعدل.
        فاتورة 25,000 بخصم 5,000 => factor = 0.8
        إرجاع منتج بـ 5,000 => يُرجع 4,000
        """
        subtotal = self.get_original_subtotal()
        if subtotal <= 0:
            return 1.0
        factor = float(self.total_amount or 0) / subtotal
        return min(1.0, max(0.0, factor))

    def get_refunded_total(self):
        return sum(float(r.refund_amount or 0) for r in self.get_returns())

    def get_exchange_total(self):
        return sum(float(r.exchange_amount or 0) for r in self.get_returns())

    def get_returned_gross(self):
        return sum(float(r.items_gross or 0) for r in self.get_returns())

    # ── وقت اللعب ───────────────────────────────────────────────────
    def is_play_time_returned(self):
        """هل تم إرجاع وقت اللعب مسبقاً؟"""
        return any(bool(r.play_returned) for r in self.get_returns())

    def get_play_refund_total(self):
        return sum(float(r.play_refund or 0) for r in self.get_returns())

    def get_returnable_play_price(self):
        """سعر وقت اللعب المتاح للإرجاع (0 إذا أُرجع مسبقاً أو لا يوجد)."""
        if self.is_play_time_returned():
            return 0.0
        return float(self.play_time_price or 0)

    def can_return_play_time(self):
        return self.get_returnable_play_price() > 0

    def get_net_total(self):
        """
        ✅ صافي الفاتورة النهائي — هذا ما تستخدمه التقارير ولوحة التحكم.
        الأصلي - المُرجع + قيمة منتجات الاستبدال.
        """
        net = (float(self.total_amount or 0)
               - self.get_refunded_total()
               + self.get_exchange_total())
        return max(0.0, net)

    def get_returned_qty_map(self):
        """{pos_order_item_id: الكمية المرجعة}"""
        qty_map = {}
        for ret in self.get_returns():
            for item in (ret.items or []):
                if item.order_item_id:
                    qty_map[item.order_item_id] = qty_map.get(item.order_item_id, 0) + int(item.quantity or 0)
        return qty_map

    def get_exchange_order_ids(self):
        """أرقام الطلبات التي أُنشئت كمنتجات استبدال."""
        return {r.exchange_order_id for r in self.get_returns() if r.exchange_order_id}

    def get_all_items(self):
        items = []
        for order in (self.orders or []):
            items.extend(order.items or [])
        return items

    def get_return_lines(self):
        """
        كل أسطر الفاتورة مع الكمية المباعة والمرجعة والمتبقية.
        تُستخدم في صفحة الفاتورة وفي التحقق من الكميات.
        """
        qty_map = self.get_returned_qty_map()
        exchange_orders = self.get_exchange_order_ids()
        lines = []
        for order in (self.orders or []):
            for item in (order.items or []):
                sold = int(item.quantity or 0)
                returned = int(qty_map.get(item.id, 0))
                lines.append({
                    'item': item,
                    'order_id': order.id,
                    'is_exchange': order.id in exchange_orders,
                    'product': item.product,
                    'price': float(item.price or 0),
                    'sold_qty': sold,
                    'returned_qty': returned,
                    'remaining_qty': max(0, sold - returned),
                    'sold_total': float(item.price or 0) * sold,
                })
        return lines

    def get_returnable_count(self):
        return sum(l['remaining_qty'] for l in self.get_return_lines())

    def get_returned_items_flat(self):
        """كل المنتجات المرجعة مجمّعة، للعرض في الفاتورة المطبوعة."""
        flat = []
        for ret in self.get_returns():
            for item in (ret.items or []):
                flat.append(item)
        return flat

    # ── Split payments ──────────────────────────────────────────────
    @classmethod
    def payment_filter(cls, method):
        """Filter for bills paid with this method. 'gift' also finds split bills with a gift card part."""
        cond = cls.payment_method == method
        if method == 'gift':
            from app.models.pos_payment import POSPayment
            cond = db.or_(cond, cls.id.in_(db.select(POSPayment.session_id).where(POSPayment.method == 'gift')))
        return cond

    @property
    def is_split(self):
        return self.payment_method == 'split'

    def payment_parts(self):
        return list(getattr(self, 'payments', None) or [])

    def payment_breakdown(self):
        """Net total by method, e.g. {'cash': 30000, 'card': 10000}.

        For a split bill each part keeps its share of the net total, so returns and
        exchanges made later shrink or grow every part proportionally.
        """
        net = self.get_net_total()
        parts = self.payment_parts() if self.is_split else []
        if not parts:
            return {(self.payment_method or 'cash'): net}
        paid = sum(float(p.amount or 0) for p in parts) or 1.0
        out = {}
        for p in parts:
            out[p.method] = out.get(p.method, 0.0) + net * float(p.amount or 0) / paid
        return out

    def to_dict(self):
        return {
            'id': self.id,
            'session_type': self.session_type,
            'location_name': self.get_location_name(),
            'customer_name': self.customer_name,
            'start_time': str(self.start_time),
            'status': self.status,
            'payment_method': self.payment_method,
            'payments': [{'payer': p.payer, 'method': p.method, 'amount': p.amount} for p in self.payment_parts()],
            'total_amount': self.total_amount,
            'net_total': self.get_net_total(),
            'refunded_total': self.get_refunded_total(),
            'exchange_total': self.get_exchange_total(),
            'has_returns': self.has_returns,
            'play_time_minutes': self.play_time_minutes,
            'play_time_price': self.play_time_price,
            'auto_discount': self.auto_discount,
            'manual_discount': self.manual_discount,
            'discount_note': self.discount_note,
            'orders_count': len(self.orders)
        }


# يجب أن يُستورد بعد تعريف POSSession حتى تعمل علاقة backref('returns')
from app.models.pos_return import POSReturn, POSReturnItem  # noqa: E402,F401