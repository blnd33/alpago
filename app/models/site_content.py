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
