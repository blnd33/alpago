"""One part of a split POS bill (e.g. four players paying 10,000 IQD each)."""
from datetime import datetime

from app import db

PAYMENT_METHODS = ('cash', 'card')


class POSPayment(db.Model):
    __tablename__ = 'pos_payment'

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey('pos_session.id', ondelete='CASCADE'), nullable=False, index=True)
    payer = db.Column(db.String(100))
    method = db.Column(db.String(20), nullable=False, default='cash')
    amount = db.Column(db.Float, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.now)

    session = db.relationship('POSSession', backref=db.backref('payments', lazy=True, cascade='all, delete-orphan',
                                                               order_by='POSPayment.id'))
