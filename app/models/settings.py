from app import db
from datetime import datetime


# Toggleable modules: key -> column name
MODULES = {
    'store': 'module_store',
    'sheets': 'module_sheets',
    'training': 'module_training',
    'tournaments': 'module_tournaments',
    'members': 'module_members',
}


class Settings(db.Model):
    __tablename__ = 'settings'

    id = db.Column(db.Integer, primary_key=True)

    # Opening hours (closing_hour < opening_hour means "closes after midnight")
    opening_hour = db.Column(db.Integer, default=8)
    closing_hour = db.Column(db.Integer, default=1)

    # Pricing (IQD)
    price_per_hour = db.Column(db.Integer, default=40000)

    # Happy-hour discount window
    discount_percentage = db.Column(db.Integer, default=25)
    discount_amount = db.Column(db.Integer, default=10000)
    discount_start_hour = db.Column(db.Integer, default=12)
    discount_end_hour = db.Column(db.Integer, default=16)

    # Venue info
    site_name = db.Column(db.String(100), default='Alpago')
    tagline = db.Column(db.String(200), default='Padel, privately.')
    phone = db.Column(db.String(20))
    whatsapp = db.Column(db.String(20))
    email = db.Column(db.String(100))
    address = db.Column(db.Text)
    map_url = db.Column(db.String(500))

    # Social media
    facebook_url = db.Column(db.String(200))
    instagram_url = db.Column(db.String(200))
    twitter_url = db.Column(db.String(200))
    tiktok_url = db.Column(db.String(200))

    # Modules (on/off)
    module_store = db.Column(db.Boolean, default=False, nullable=False)
    module_gaming = db.Column(db.Boolean, default=False, nullable=False)
    module_tapane = db.Column(db.Boolean, default=False, nullable=False)
    module_sheets = db.Column(db.Boolean, default=False, nullable=False)
    module_training = db.Column(db.Boolean, default=True, nullable=False)
    module_tournaments = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())

    module_members = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())

    # Membership loyalty stamps (each rule can be switched off)
    loyalty_court_on = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())
    loyalty_court_target = db.Column(db.Integer, default=5, nullable=False, server_default='5')      # paid bookings -> 1 free hour
    loyalty_lounge_on = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())
    loyalty_lounge_spend = db.Column(db.Integer, default=20000, nullable=False, server_default='20000')  # IQD per stamp
    loyalty_lounge_target = db.Column(db.Integer, default=5, nullable=False, server_default='5')     # stamps -> reward
    loyalty_lounge_reward = db.Column(db.Integer, default=10000, nullable=False, server_default='10000')  # credit added
    member_online_booking = db.Column(db.Boolean, default=True, nullable=False, server_default=db.true())
    winback_message = db.Column(db.Text)   # "we miss you" WhatsApp text for inactive members ({name}, {link})

    # Monthly PDF report emailed to the owner on the 1st of each month
    monthly_report_on = db.Column(db.Boolean, default=False, nullable=False, server_default=db.false())
    report_emails = db.Column(db.String(300))            # comma-separated recipients
    monthly_report_last = db.Column(db.String(7))        # 'YYYY-MM' of the last month sent

    # Products: alert when stock falls to this level (each product can override it)
    low_stock_threshold = db.Column(db.Integer, default=5, nullable=False, server_default='5')

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self):
        return f'<Settings {self.site_name}>'

    @property
    def closes_after_midnight(self):
        return (self.closing_hour or 0) < (self.opening_hour or 0)

    def module_on(self, key: str) -> bool:
        col = MODULES.get(key)
        return bool(getattr(self, col, False)) if col else False

    @property
    def modules(self):
        return {k: self.module_on(k) for k in MODULES}

    def to_dict(self):
        return {
            'id': self.id,
            'opening_hour': self.opening_hour,
            'closing_hour': self.closing_hour,
            'price_per_hour': self.price_per_hour,
            'discount_percentage': self.discount_percentage,
            'discount_amount': self.discount_amount,
            'discount_start_hour': self.discount_start_hour,
            'discount_end_hour': self.discount_end_hour,
            'site_name': self.site_name,
            'tagline': self.tagline,
            'phone': self.phone,
            'whatsapp': self.whatsapp,
            'email': self.email,
            'address': self.address,
            'modules': self.modules,
        }
