import secrets
from datetime import datetime, timedelta
from app import db

_CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'  # no 0/O/1/I


def generate_booking_code():
    """Short human-friendly code, e.g. ALP-7K2Q9X."""
    while True:
        code = 'ALP-' + ''.join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        if not Booking.query.filter_by(booking_code=code).first():
            return code


class Booking(db.Model):
    __tablename__ = 'booking'

    id = db.Column(db.Integer, primary_key=True)
    booking_code = db.Column(db.String(16), unique=True, index=True)
    stadium_id = db.Column(db.Integer, db.ForeignKey('stadium.id'), nullable=False)

    # Customer Info
    customer_name = db.Column(db.String(100), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=False)
    customer_email = db.Column(db.String(100))

    # Booking Details
    date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    duration_hours = db.Column(db.Integer, nullable=False)

    # Pricing
    original_price = db.Column(db.Float, nullable=False, default=0)
    discount_percentage = db.Column(db.Integer, default=0)
    discount_amount = db.Column(db.Float, default=0)
    final_price = db.Column(db.Float, nullable=False, default=0)

    # Status: pending, pending_cancel, confirmed, completed, cancelled
    status = db.Column(db.String(20), default='pending')

    # External integration fields (Tapane)
    source = db.Column(db.String(20), nullable=False, default='website')  # website | tapane | admin | series
    series_id = db.Column(db.Integer, db.ForeignKey('booking_series.id', ondelete='SET NULL'), nullable=True, index=True)
    # Membership card: who booked, and how much was paid from card credit (refunded if cancelled)
    member_id = db.Column(db.Integer, db.ForeignKey('member.id', ondelete='SET NULL'), nullable=True, index=True)
    paid_from_credit = db.Column(db.Float, nullable=False, default=0, server_default='0')
    # How many times the guest moved it online (Admin > Website > Extras sets the limit)
    move_count = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    external_booking_id = db.Column(db.String(120), nullable=True, index=True)
    external_status = db.Column(db.String(50), nullable=True)
    last_synced_at = db.Column(db.DateTime, nullable=True)

    # Google Sheets sync tracking
    sheet_sent = db.Column(db.Boolean, default=False)
    sheet_sent_at = db.Column(db.DateTime, nullable=True)
    sheet_last_error = db.Column(db.Text, nullable=True)

    # Notes and rejection reason
    notes = db.Column(db.Text)
    rejection_reason = db.Column(db.String(255))

    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    confirmed_at = db.Column(db.DateTime)
    confirmed_by = db.Column(db.Integer, db.ForeignKey('user.id'))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not self.booking_code:
            self.booking_code = generate_booking_code()

    @property
    def code(self):
        return self.booking_code or f'#{self.id}'

    def __repr__(self):
        return f'<Booking {self.id} - {self.customer_name} - {self.date}>'

    @property
    def display_date(self):
        """
        ✅ التاريخ الذي يراه الأدمن — نفس التاريخ الذي اختاره المستخدم.
        الساعات بعد منتصف الليل (00:00 → 03:00) محفوظة على اليوم التالي في DB،
        لكن نعرضها بالتاريخ السابق (اليوم الذي اختاره المستخدم).

        مثال:
        DB: date=Mar22, start=01:00 → display_date=Mar21
        DB: date=Mar21, start=20:00 → display_date=Mar21 (لا تغيير)
        """
        try:
            from app.models.settings import Settings
            settings = Settings.query.first()
            opening_hour = int(settings.opening_hour or 12) if settings else 12
            closing_hour = int(settings.closing_hour or 4) if settings else 4

            if not self.start_time or not self.date:
                return self.date

            start_hour = self.start_time.hour

            # إذا كان وقت الإغلاق بعد منتصف الليل (closing < opening)
            # والساعة في نطاق ما بعد منتصف الليل (0..closing)
            # → الأدمن يجب أن يرى اليوم السابق
            if opening_hour > closing_hour and start_hour < closing_hour:
                return self.date - timedelta(days=1)

            return self.date

        except Exception:
            return self.date

    @property
    def display_date_str(self):
        """التاريخ كـ string للعرض في الـ templates"""
        d = self.display_date
        return str(d) if d else ''

    def to_dict(self):
        return {
            'id': self.id,
            'booking_code': self.booking_code,
            'stadium_name': self.stadium.name if self.stadium else 'N/A',
            'stadium_id': self.stadium_id,
            'customer_name': self.customer_name,
            'customer_phone': self.customer_phone,
            'customer_email': self.customer_email,
            'date': str(self.date),
            'display_date': self.display_date_str,  # ✅ التاريخ الصحيح للعرض
            'start_time': str(self.start_time) if self.start_time else None,
            'end_time': str(self.end_time) if self.end_time else None,
            'duration_hours': self.duration_hours,
            'original_price': self.original_price,
            'discount_percentage': self.discount_percentage,
            'discount_amount': self.discount_amount,
            'final_price': self.final_price,
            'status': self.status,
            'source': self.source,
            'series_id': self.series_id,
            'member_id': self.member_id,
            'paid_from_credit': self.paid_from_credit,
            'external_booking_id': self.external_booking_id,
            'external_status': self.external_status,
            'last_synced_at': str(self.last_synced_at) if self.last_synced_at else None,
            'notes': self.notes,
            'rejection_reason': self.rejection_reason,
            'created_at': str(self.created_at) if self.created_at else None,
            'confirmed_at': str(self.confirmed_at) if self.confirmed_at else None,
            'sheet_sent': bool(self.sheet_sent),
            'sheet_sent_at': str(self.sheet_sent_at) if self.sheet_sent_at else None,
            'sheet_last_error': self.sheet_last_error
        }

    def get_status_badge(self):
        badges = {
            'pending': 'badge-pending',
            'pending_cancel': 'badge-warning',
            'confirmed': 'badge-confirmed',
            'completed': 'badge-completed',
            'cancelled': 'badge-cancelled',
            'no_show': 'badge-cancelled'
        }
        return badges.get(self.status, 'badge-secondary')

    def get_status_text(self, lang='ar'):
        texts = {
            'pending': {
                'ar': 'قيد الانتظار',
                'ku': 'چاڤەڕێ',
                'en': 'Pending'
            },
            'pending_cancel': {
                'ar': 'طلب إلغاء',
                'ku': 'داخوازا هەلوەشاندنێ',
                'en': 'Cancel Request'
            },
            'confirmed': {
                'ar': 'مؤكد',
                'ku': 'پشتڕاستکری',
                'en': 'Confirmed'
            },
            'completed': {
                'ar': 'مكتمل',
                'ku': 'ب دوماهی هات',
                'en': 'Completed'
            },
            'cancelled': {
                'ar': 'ملغي',
                'ku': 'هەلوەشاندی',
                'en': 'Cancelled'
            },
            'no_show': {
                'ar': 'لم يحضر',
                'ku': 'نەهات',
                'en': 'No-show'
            }
        }
        return texts.get(self.status, {}).get(lang, self.status)