from app import db
from datetime import datetime

# تأكيد تسجيل الموديلات المرتبطة قبل إعداد العلاقات
from app.models.pos_order import POSOrder, POSOrderItem  # noqa: F401
from app.models.product import Product  # noqa: F401
from app.models.user import User  # noqa: F401


class POSReturn(db.Model):
    """
    إرجاع / استبدال على فاتورة (جلسة POS مدفوعة).

    A single return document attached to a paid POS session.
    It can be:
      - partial  : بعض المنتجات فقط
      - full     : كل المنتجات المتبقية
      - exchange : إرجاع + إعطاء منتجات بديلة

    Money logic (all values in IQD):
      items_gross     = مجموع (سعر × كمية) للمنتجات المرجعة (قبل توزيع الخصم)
      refund_amount   = قيمة الإرجاع بعد توزيع خصم الفاتورة عليها
      exchange_amount = قيمة المنتجات البديلة التي أخذها الزبون
      balance         = refund_amount - exchange_amount
                        موجب  => نرجع فلوس للزبون
                        سالب  => الزبون يدفع الفرق
    """
    __tablename__ = 'pos_return'

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('pos_session.id'), nullable=False, index=True)

    # partial | full | exchange
    return_type = db.Column(db.String(20), default='partial', nullable=False)

    items_gross = db.Column(db.Float, default=0)

    # refund_amount = إجمالي ما يُرد للزبون (المنتجات + وقت اللعب)
    refund_amount = db.Column(db.Float, default=0)

    # جزء وقت اللعب من refund_amount (للعرض في الفاتورة فقط)
    play_refund = db.Column(db.Float, default=0)
    play_returned = db.Column(db.Boolean, default=False)

    exchange_amount = db.Column(db.Float, default=0)
    balance = db.Column(db.Float, default=0)

    # طريقة تسوية الفرق: cash / card / debt
    refund_method = db.Column(db.String(20), default='cash')

    # هل رجعت المنتجات للمخزن؟
    restocked = db.Column(db.Boolean, default=True)

    # الطلب الجديد الذي يحمل منتجات الاستبدال (إن وجد)
    exchange_order_id = db.Column(db.Integer, db.ForeignKey('pos_order.id'), nullable=True)

    reason = db.Column(db.Text)

    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.now, index=True)

    # Relationships
    session = db.relationship(
        'POSSession',
        backref=db.backref('returns', lazy=True, cascade='all, delete-orphan',
                           order_by='POSReturn.id')
    )
    user = db.relationship('User')
    exchange_order = db.relationship('POSOrder', foreign_keys=[exchange_order_id])

    items = db.relationship(
        'POSReturnItem',
        backref='pos_return',
        lazy=True,
        cascade='all, delete-orphan'
    )

    def __repr__(self):
        return f'<POSReturn {self.id} session={self.session_id} refund={self.refund_amount}>'

    @property
    def is_exchange(self):
        return float(self.exchange_amount or 0) > 0

    @property
    def customer_gets_back(self):
        """المبلغ الذي يُعاد للزبون (0 إذا كان عليه فرق)."""
        return max(0.0, float(self.balance or 0))

    @property
    def customer_pays(self):
        """المبلغ الذي يدفعه الزبون كفرق استبدال (0 إذا لا يوجد)."""
        return max(0.0, -float(self.balance or 0))

    def to_dict(self):
        return {
            'id': self.id,
            'session_id': self.session_id,
            'return_type': self.return_type,
            'items_gross': float(self.items_gross or 0),
            'refund_amount': float(self.refund_amount or 0),
            'play_refund': float(self.play_refund or 0),
            'play_returned': bool(self.play_returned),
            'exchange_amount': float(self.exchange_amount or 0),
            'balance': float(self.balance or 0),
            'refund_method': self.refund_method,
            'restocked': bool(self.restocked),
            'reason': self.reason,
            'created_at': str(self.created_at) if self.created_at else None,
            'items': [i.to_dict() for i in (self.items or [])],
        }


class POSReturnItem(db.Model):
    __tablename__ = 'pos_return_item'

    id = db.Column(db.Integer, primary_key=True)
    return_id = db.Column(db.Integer, db.ForeignKey('pos_return.id'), nullable=False, index=True)

    # السطر الأصلي في الفاتورة (قد يكون NULL لو حُذف)
    order_item_id = db.Column(db.Integer, db.ForeignKey('pos_order_item.id'), nullable=True, index=True)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=True)

    quantity = db.Column(db.Integer, nullable=False, default=1)
    price = db.Column(db.Float, nullable=False, default=0)  # سعر الوحدة وقت البيع

    created_at = db.Column(db.DateTime, default=datetime.now)

    product = db.relationship('Product')
    order_item = db.relationship('POSOrderItem')

    def __repr__(self):
        return f'<POSReturnItem {self.id} qty={self.quantity}>'

    @property
    def subtotal(self):
        return float(self.price or 0) * int(self.quantity or 0)

    def get_product_name(self):
        p = self.product
        if not p:
            return 'N/A'
        return p.name_ku or p.name_ar or p.name_en or 'N/A'

    def to_dict(self):
        return {
            'id': self.id,
            'order_item_id': self.order_item_id,
            'product_id': self.product_id,
            'product_name': self.get_product_name(),
            'quantity': int(self.quantity or 0),
            'price': float(self.price or 0),
            'subtotal': self.subtotal,
        }
