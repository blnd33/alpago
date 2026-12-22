"""
Sends web push reminders to customers 1 hour and 15 minutes before their booking.
Runs as a background APScheduler job every 5 minutes.
"""
import json
from datetime import datetime, timedelta
from app.utils.formatting import format_clock


def check_and_send_reminders(app):
    with app.app_context():
        try:
            from app import db
            from app.models.customer_push_subscription import CustomerPushSubscription
            from app.models.booking import Booking
            from app.models.gaming_booking import GamingBooking
            from pywebpush import webpush, WebPushException
            from app.services.push_service import _ensure_keys, vapid_claims

            priv_file, _ = _ensure_keys()
            now = datetime.now()
            stale = []

            def send(sub, title, body, url):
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
                    return True
                except WebPushException as e:
                    status = getattr(e.response, 'status_code', None) if hasattr(e, 'response') else None
                    if status in (404, 410):
                        stale.append(sub)
                    return False
                except Exception:
                    return False

            subs = CustomerPushSubscription.query.all()

            for sub in subs:
                # Resolve the booking
                b = sub.booking or sub.gaming_booking
                if not b:
                    if sub.waitlist_entry_id or sub.gift_card_id or sub.member_id:  # waitlist, gift or card: not a booking
                        continue
                    stale.append(sub)
                    continue

                # Only remind confirmed sessions
                if getattr(b, 'status', 'confirmed') in ('cancelled', 'completed', 'pending', 'pending_cancel'):
                    continue

                # Build booking datetime
                booking_dt = datetime.combine(b.date, b.start_time)

                # Skip past bookings
                if booking_dt < now:
                    continue

                minutes_until = (booking_dt - now).total_seconds() / 60

                # 1-hour reminder (between 55 and 65 min)
                if 55 <= minutes_until <= 65 and not sub.reminder_1h_sent:
                    if sub.booking:
                        loc = sub.booking.stadium.name if sub.booking.stadium else 'Court'
                    else:
                        loc = sub.gaming_booking.gaming_station.name if sub.gaming_booking.gaming_station else 'Station'

                    name = sub.customer_name or 'Customer'
                    sent = send(
                        sub,
                        title="1 hour until your session",
                        body=f"Hi {name}! Your booking at {loc} starts at {format_clock(b.start_time)}. Get ready!",
                        url="/"
                    )
                    if sent:
                        sub.reminder_1h_sent = True

                # 15-min reminder (between 10 and 20 min)
                elif 10 <= minutes_until <= 20 and not sub.reminder_15m_sent:
                    if sub.booking:
                        loc = sub.booking.stadium.name if sub.booking.stadium else 'Court'
                    else:
                        loc = sub.gaming_booking.gaming_station.name if sub.gaming_booking.gaming_station else 'Station'

                    name = sub.customer_name or 'Customer'
                    sent = send(
                        sub,
                        title="15 minutes — almost time!",
                        body=f"Hi {name}! {loc} session starts in ~15 min. Head over now!",
                        url="/"
                    )
                    if sent:
                        sub.reminder_15m_sent = True

            for sub in stale:
                db.session.delete(sub)

            db.session.commit()

        except Exception as e:
            print(f'Reminder scheduler error: {e}')


def start_scheduler(app):
    from apscheduler.schedulers.background import BackgroundScheduler

    scheduler = BackgroundScheduler(daemon=True)
    scheduler.add_job(
        func=check_and_send_reminders,
        args=[app],
        trigger='interval',
        minutes=5,
        id='booking_reminders',
        replace_existing=True
    )
    from app.services.monthly_report import run_scheduled
    scheduler.add_job(
        func=run_scheduled,
        args=[app],
        trigger='cron',
        minute=7,                     # hourly; sends last month's report once, from 08:00 on the 1st
        id='monthly_report',
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.add_job(
        func=_monthly_perks,
        args=[app],
        trigger='cron',
        minute=17,                    # hourly; each member gets their card's monthly perks once a month
        id='monthly_perks',
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.add_job(
        func=_gift_reminders,
        args=[app],
        trigger='cron',
        minute=27,                    # hourly; acts in the day (10:00-20:59 venue time), each reminder once
        id='gift_expiry_reminders',          # and membership card expiry reminders
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    from app.services.backup_service import run_nightly
    scheduler.add_job(
        func=run_nightly,
        args=[app],
        trigger='cron',
        minute=47,                    # hourly; one database backup a venue day from 04:00, photos weekly
        id='nightly_backup',
        replace_existing=True,
        misfire_grace_time=1800,
        coalesce=True,
    )
    scheduler.start()
    return scheduler


def _gift_reminders(app):
    with app.app_context():
        try:
            from app.services import site_extras
            from app.services.gift_service import send_expiry_reminders
            if 10 <= site_extras.now().hour <= 20:      # never wake anyone at night
                send_expiry_reminders()
        except Exception as e:
            print(f'Gift reminder error: {e}')
        try:   # membership cards, in the same daytime window
            from app.services import site_extras
            from app.services.membership_service import send_card_expiry_reminders
            if 10 <= site_extras.now().hour <= 20:
                send_card_expiry_reminders()
        except Exception as e:
            print(f'Card reminder error: {e}')


def _monthly_perks(app):
    with app.app_context():
        try:
            from app.services.membership_service import grant_monthly_perks_all
            grant_monthly_perks_all()
        except Exception as e:
            print(f'Monthly perks error: {e}')
