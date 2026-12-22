"""
Web Push notification service.
VAPID keys are auto-generated and saved to instance/ on first run.
"""
import os
import json
import base64
from pathlib import Path
from app.utils.formatting import format_clock

_PRIV_FILE = None
_PUB_KEY = None


def _get_instance_dir():
    from flask import current_app
    return current_app.instance_path


def _ensure_keys():
    global _PRIV_FILE, _PUB_KEY
    if _PRIV_FILE and _PUB_KEY:
        return _PRIV_FILE, _PUB_KEY

    instance = _get_instance_dir()
    priv_path = os.path.join(instance, 'vapid_private.pem')
    pub_path = os.path.join(instance, 'vapid_public.txt')

    if not os.path.exists(priv_path):
        from pywebpush import Vapid
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        v = Vapid()
        v.generate_keys()
        with open(priv_path, 'wb') as f:
            f.write(v.private_pem())
        pub_bytes = v.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        pub_b64 = base64.urlsafe_b64encode(pub_bytes).rstrip(b'=').decode()
        with open(pub_path, 'w') as f:
            f.write(pub_b64)
        print(f'VAPID keys generated and saved to {instance}')

    with open(pub_path, 'r') as f:
        _PUB_KEY = f.read().strip()

    _PRIV_FILE = priv_path
    return _PRIV_FILE, _PUB_KEY


def vapid_claims():
    return {'sub': os.getenv('VAPID_SUBJECT', 'mailto:hello@alpago.iq')}


def get_vapid_public_key():
    _, pub = _ensure_keys()
    return pub


def send_push_to_admins(title: str, body: str, url: str = '/admin/dashboard'):
    """Send a web push notification to every subscribed admin."""
    try:
        from app import db
        from app.models.push_subscription import PushSubscription
        from pywebpush import webpush, WebPushException

        priv_file, _ = _ensure_keys()
        subscriptions = PushSubscription.query.all()
        stale = []

        for sub in subscriptions:
            try:
                webpush(
                    subscription_info={
                        'endpoint': sub.endpoint,
                        'keys': {'p256dh': sub.p256dh, 'auth': sub.auth}
                    },
                    data=json.dumps({'title': title, 'body': body, 'url': url}),
                    vapid_private_key=priv_file,
                    vapid_claims=vapid_claims()
                )
            except WebPushException as e:
                status = getattr(e.response, 'status_code', None) if hasattr(e, 'response') else None
                if status in (404, 410):
                    stale.append(sub)
            except Exception:
                pass

        for sub in stale:
            db.session.delete(sub)
        if stale:
            db.session.commit()

    except Exception as e:
        print(f'Push error: {e}')


def send_push_to_booking_customer(booking, title: str, body: str, url: str = '/'):
    """Push to every browser the customer subscribed from for this booking.

    Returns the number of notifications delivered (0 means: use the WhatsApp fallback).
    """
    from app.models.customer_push_subscription import CustomerPushSubscription
    return send_push_to_subscriptions(CustomerPushSubscription.query.filter_by(booking_id=booking.id).all(),
                                      title, body, url)


def send_push_to_subscriptions(subs, title: str, body: str, url: str = '/'):
    """Push to these guest browsers; drop the ones that are gone. Returns how many were delivered."""
    sent = 0
    try:
        from app import db
        from pywebpush import webpush, WebPushException

        priv_file, _ = _ensure_keys()
        stale = []
        for sub in subs:
            try:
                webpush(
                    subscription_info={'endpoint': sub.endpoint,
                                       'keys': {'p256dh': sub.p256dh, 'auth': sub.auth}},
                    data=json.dumps({'title': title, 'body': body, 'url': url}),
                    vapid_private_key=priv_file,
                    vapid_claims=vapid_claims(),
                )
                sent += 1
            except WebPushException as e:
                status = getattr(getattr(e, 'response', None), 'status_code', None)
                if status in (404, 410):
                    stale.append(sub)
            except Exception:
                pass
        for sub in stale:
            db.session.delete(sub)
        if stale:
            db.session.commit()
    except Exception as e:
        print(f'Customer push error: {e}')
    return sent


def booking_whatsapp_url(booking, status: str, site_name: str = 'Alpago'):
    """wa.me link with a prefilled status message to the customer (manual fallback)."""
    from urllib.parse import quote
    phone = ''.join(ch for ch in (booking.customer_phone or '') if ch.isdigit())
    if phone.startswith('00'):
        phone = phone[2:]
    elif phone.startswith('0'):
        phone = '964' + phone[1:]
    if not phone:
        return None
    when = f"{booking.display_date.strftime('%d %b %Y') if booking.display_date else ''} " \
           f"{format_clock(booking.start_time) if booking.start_time else ''}".strip()
    court = booking.stadium.name if booking.stadium else ''
    if status == 'confirmed':
        msg = f"{site_name}: your booking {booking.code} ({court}, {when}) is confirmed. See you on court."
    elif status == 'cancelled':
        msg = f"{site_name}: we're sorry, your booking {booking.code} ({court}, {when}) could not be confirmed."
    elif status == 'cancel_accepted':
        msg = f"{site_name}: as you asked, your booking {booking.code} ({court}, {when}) is cancelled."
    elif status == 'cancel_declined':
        msg = (f"{site_name}: we could not cancel your booking {booking.code} ({court}, {when}) this close to the start. "
               f"It stays booked. Message us if you need help.")
    else:
        msg = f"{site_name}: update on your booking {booking.code} ({court}, {when}): {status}."
    return f"https://wa.me/{phone}?text={quote(msg)}"
