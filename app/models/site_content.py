"""Website content edited in Admin > Website.

SiteText    one row per website text the admin changed (key -> en / ar / ku).
            An empty value falls back to the built-in text in translations_site.py.
SiteOption  small website settings stored as text: brand colours, which home
            sections are shown, the announcement bar on/off.
"""
from datetime import datetime

from app import db


class SiteText(db.Model):
    __tablename__ = 'site_text'

    key = db.Column(db.String(80), primary_key=True)
    en = db.Column(db.Text)
    ar = db.Column(db.Text)
    ku = db.Column(db.Text)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class SiteOption(db.Model):
    __tablename__ = 'site_option'

    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text)
    updated_at = db.Column(db.DateTime, default=datetime.now, onupdate=datetime.now)


class Sponsor(db.Model):
    """A sponsor shown in the moving bar at the top of the website (Admin > Website > Sponsors)."""
    __tablename__ = 'sponsor'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    logo = db.Column(db.String(200))            # file name in static/uploads/sponsors, or None
    url = db.Column(db.String(300))             # optional link to the sponsor's site or Instagram
    sort_order = db.Column(db.Integer, default=0, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now)

    @property
    def logo_url(self):
        return f'/static/uploads/sponsors/{self.logo}' if self.logo else None
