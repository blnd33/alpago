"""Guests turn on reminders for one booking or coach session from its private page.

A browser has one push subscription (one row per endpoint). The latest thing the guest asked to be reminded of
wins: its reminder flags start fresh and the other links are cleared, so the scheduler sends for that one.
"""
from flask import session

from app import db
from app.models.customer_push_subscription import CustomerPushSubscription

TARGETS = ('booking_id', 'gaming_booking_id', 'coach_lesson_id')


def save(data, name, **target):
    endpoint, p256dh, auth = data.get('endpoint'), data.get('p256dh'), data.get('auth')
    if not (endpoint and p256dh and auth) or len(endpoint) > 2000:
        return False
    sub = CustomerPushSubscription.query.filter_by(endpoint=endpoint).first()
    if not sub:
        sub = CustomerPushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth)
        db.session.add(sub)
    changed = any(getattr(sub, k) != target.get(k) for k in TARGETS)
    sub.p256dh, sub.auth = p256dh, auth
    for k in TARGETS:
        setattr(sub, k, target.get(k))
    if changed:
        sub.reminder_1h_sent = sub.reminder_15m_sent = False
    sub.customer_name = (name or '')[:100]
    sub.lang = (session.get('lang') or 'en')[:5]
    db.session.commit()
    return True
