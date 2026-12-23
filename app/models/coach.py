import json
import secrets
from datetime import datetime
from app import db


class Coach(db.Model):
    __tablename__ = 'coach'

    STATUS_AVAILABLE = 'available'
    STATUS_COMING_SOON = 'coming_soon'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    image = db.Column(db.String(255), nullable=True)
    bio = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default=STATUS_AVAILABLE)
    is_active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Private lessons booked online
    phone = db.Column(db.String(20))
    lesson_price = db.Column(db.Integer, nullable=False, default=0, server_default='0')   # IQD per hour, court included
    weekly_hours = db.Column(db.Text)            # JSON {"0": [16, 17], ...}: weekday (Mon=0) -> start hours
    takes_lessons = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    schedule_token = db.Column(db.String(48), unique=True, index=True)   # coach's private schedule link

    # Public profile page (/coaches/<id>)
    title = db.Column(db.String(80))              # "Head coach", "Former national player"…
    years_experience = db.Column(db.Integer)
    levels = db.Column(db.String(60))             # "beginner,intermediate,advanced,kids"
    languages = db.Column(db.String(120))         # free text: "Kurdish, Arabic, English"
    specialties = db.Column(db.Text)              # one per line
    instagram = db.Column(db.String(60))          # handle, without @
    packages = db.Column(db.Text)                 # JSON [{"s": 6, "p": 200000}, ...]: sessions -> package price
    MAX_PACKAGES = 4
    pay_mode = db.Column(db.String(10))           # how the coach is paid: 'percent' of session money, 'hourly', or None
    pay_rate = db.Column(db.Integer)              # percent (1-100) or IQD per hour taught

    PROFILE_LEVELS = ('beginner', 'intermediate', 'advanced', 'kids')

    training_requests = db.relationship(
        'CoachTrainingRequest',
        backref='coach',
        lazy=True,
        cascade='all, delete-orphan'
    )

    lessons = db.relationship('CoachLesson', backref='coach', lazy='dynamic', cascade='all, delete-orphan')

    def __repr__(self):
        return f'<Coach {self.id} - {self.name}>'

    # ---------- profile ----------
    @property
    def level_list(self):
        have = {x.strip() for x in (self.levels or '').split(',')}
        return [lv for lv in self.PROFILE_LEVELS if lv in have]

    @property
    def specialty_list(self):
        return [ln.strip(' -•\t') for ln in (self.specialties or '').splitlines() if ln.strip(' -•\t')][:12]

    @property
    def instagram_handle(self):
        h = (self.instagram or '').strip()
        for pre in ('https://', 'http://', 'www.', 'instagram.com/'):
            if h.lower().startswith(pre):
                h = h[len(pre):]
        h = h.strip('/@ ').split('/')[0].split('?')[0]
        return h if h and all(ch.isalnum() or ch in '._' for ch in h) else ''

    @property
    def package_list(self):
        """Packages, fewest sessions first, with the saving against single sessions and the best value marked."""
        try:
            raw = json.loads(self.packages or '[]')
        except ValueError:
            raw = []
        single = int(self.lesson_price or 0)
        out = []
        for i, x in enumerate(raw if isinstance(raw, list) else []):
            try:
                n, price = int(x.get('s')), int(x.get('p'))
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= n <= 100 and price > 0:
                out.append({'i': i, 'sessions': n, 'price': price, 'each': price / n,
                            'save': max(0, n * single - price) if single else 0, 'best': False})
        out.sort(key=lambda p: (p['sessions'], p['price']))
        saving = [p for p in out if p['save'] > 0]
        if len(out) > 1 and saving:
            min(saving, key=lambda p: (p['each'], -p['sessions']))['best'] = True
        return out

    def package(self, index):
        return next((p for p in self.package_list if p['i'] == index), None)

    def set_profile(self, form):
        """Read the profile fields of the admin coach form."""
        self.title = (form.get('title') or '').strip()[:80] or None
        try:
            years = int(form.get('years_experience') or 0)
        except ValueError:
            years = 0
        self.years_experience = years if 0 < years < 70 else None
        self.levels = ','.join(lv for lv in self.PROFILE_LEVELS if lv in form.getlist('levels')) or None
        self.languages = (form.get('languages') or '').strip()[:120] or None
        self.specialties = '\n'.join(ln.strip() for ln in (form.get('specialties') or '').splitlines() if ln.strip())[:2000] or None
        self.instagram = (form.get('instagram') or '').strip()[:60] or None
        self.instagram = self.instagram_handle or None
        rows = []
        for n, price in zip(form.getlist('pkg_sessions'), form.getlist('pkg_price')):
            digits = ''.join(ch for ch in (price or '') if ch.isdigit())
            try:
                n, price = int(n or 0), int(digits or 0)
            except ValueError:
                continue
            if 1 <= n <= 100 and 0 < price < 100_000_000:
                rows.append({'s': n, 'p': price})
        self.packages = json.dumps(rows[:self.MAX_PACKAGES]) if rows else None

    # ---------- lessons ----------
    def hours_for(self, weekday):
        """Start hours the coach teaches on a weekday (0 = Monday)."""
        try:
            data = json.loads(self.weekly_hours or '{}')
        except ValueError:
            data = {}
        return sorted({int(h) % 24 for h in data.get(str(int(weekday)), [])})

    def set_weekly_hours(self, mapping):
        clean = {str(d): sorted({int(h) % 24 for h in hours}) for d, hours in mapping.items() if hours}
        self.weekly_hours = json.dumps(clean, sort_keys=True)

    @property
    def has_hours(self):
        return any(self.hours_for(d) for d in range(7))

    @property
    def bookable(self):
        """Shown on the public lessons page."""
        return bool(self.is_active and self.takes_lessons and self.is_available() and self.has_hours)

    def ensure_token(self):
        if not self.schedule_token:
            self.schedule_token = secrets.token_urlsafe(24)
        return self.schedule_token

    def rotate_token(self):
        self.schedule_token = secrets.token_urlsafe(24)

    def is_available(self):
        return self.status == self.STATUS_AVAILABLE

    def is_coming_soon(self):
        return self.status == self.STATUS_COMING_SOON

    def get_status_text(self, lang='ar'):
        texts = {
            self.STATUS_AVAILABLE: {
                'ar': 'متاح',
                'ku': 'بەردەستە',
                'en': 'Available'
            },
            self.STATUS_COMING_SOON: {
                'ar': 'قريباً',
                'ku': 'ب زوویی',
                'en': 'Coming Soon'
            }
        }
        return texts.get(self.status, {}).get(lang, self.status)

    def to_dict(self):
        return {
            'id': self.id,
            'name': self.name,
            'image': self.image,
            'bio': self.bio,
            'status': self.status,
            'status_text_ar': self.get_status_text('ar'),
            'status_text_ku': self.get_status_text('ku'),
            'status_text_en': self.get_status_text('en'),
            'is_active': self.is_active,
            'created_at': str(self.created_at) if self.created_at else None
        }