"""
Sends web push reminders to customers 1 hour and 15 minutes before their booking.
Runs as a background APScheduler job every 5 minutes.
"""
import json
from datetime import datetime, timedelta
from app.utils.formatting import format_clock


# Reminder texts in the language the guest used when they turned reminders on. {name} {place} {time} {coach}
REMIND = {
    'court_1h': {
        'en': ('1 hour to your game', 'Hi {name}! {place} is yours at {time}. See you on court.'),
        'ar': ('ساعة على مباراتك', 'مرحباً {name}! {place} محجوز لك الساعة {time}. نراك في الملعب.'),
        'ku': ('دەمژمێرەک مایە بۆ یاریا تە', 'سلاڤ {name}! {place} بۆ تە یە ل دەمژمێر {time}. ل یاریگەهێ دێ تە بینین.'),
    },
    'court_15m': {
        'en': ('15 minutes to your game', 'Hi {name}! {place} starts at {time}. Time to head over.'),
        'ar': ('١٥ دقيقة على مباراتك', 'مرحباً {name}! {place} يبدأ الساعة {time}. حان وقت التوجه.'),
        'ku': ('15 خولەک مان بۆ یاریا تە', 'سلاڤ {name}! {place} ل {time} دەست پێ دکەت. وەختێ هاتنێ یە.'),
    },
    'lesson_1h': {
        'en': ('1 hour to your session', 'Hi {name}! Your session with {coach} starts at {time} on {place}.'),
        'ar': ('ساعة على جلستك', 'مرحباً {name}! جلستك مع {coach} تبدأ الساعة {time} في {place}.'),
        'ku': ('دەمژمێرەک مایە بۆ سێشنا تە', 'سلاڤ {name}! سێشنا تە دگەل {coach} ل {time} ل {place} دەست پێ دکەت.'),
    },
    'lesson_15m': {
        'en': ('15 minutes to your session', 'Hi {name}! {coach} is ready for you at {time} on {place}.'),
        'ar': ('١٥ دقيقة على جلستك', 'مرحباً {name}! {coach} بانتظارك الساعة {time} في {place}.'),
        'ku': ('15 خولەک مان بۆ سێشنا تە', 'سلاڤ {name}! {coach} ل {time} ل {place} چاڤەڕێی تە یە.'),
    },
}


def reminder_text(kind, lang, **values):
    title, body = REMIND[kind].get(lang if lang in ('en', 'ar', 'ku') else 'en')
    return title, body.format(**values)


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
                if sub.coach_lesson_id or sub.coach_lesson:
                    _remind_lesson(sub, now, send)
                    continue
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

                    title, body = reminder_text('court_1h', sub.lang, name=sub.customer_name or '', place=loc,
                                                time=format_clock(b.start_time))
                    sent = send(sub, title=title, body=body, url=_booking_url(sub))
                    if sent:
                        sub.reminder_1h_sent = True

                # 15-min reminder (between 10 and 20 min)
                elif 10 <= minutes_until <= 20 and not sub.reminder_15m_sent:
                    if sub.booking:
                        loc = sub.booking.stadium.name if sub.booking.stadium else 'Court'
                    else:
                        loc = sub.gaming_booking.gaming_station.name if sub.gaming_booking.gaming_station else 'Station'

                    title, body = reminder_text('court_15m', sub.lang, name=sub.customer_name or '', place=loc,
                                                time=format_clock(b.start_time))
                    sent = send(sub, title=title, body=body, url=_booking_url(sub))
                    if sent:
                        sub.reminder_15m_sent = True

            for sub in stale:
                db.session.delete(sub)

            db.session.commit()

        except Exception as e:
            print(f'Reminder scheduler error: {e}')


def _booking_url(sub):
    b = sub.booking
    if b and b.booking_code:
        return f'/booking/confirmation/{b.id}?code={b.booking_code}'
    return '/'


def _remind_lesson(sub, now, send):
    """1 hour and 15 minutes before a confirmed coach session."""
    x = sub.coach_lesson
    if not x or x.status != 'confirmed' or x.start_at < now:
        return
    minutes = (x.start_at - now).total_seconds() / 60
    kind = None
    if 55 <= minutes <= 65 and not sub.reminder_1h_sent:
        kind = 'lesson_1h'
    elif 10 <= minutes <= 20 and not sub.reminder_15m_sent:
        kind = 'lesson_15m'
    if not kind:
        return
    title, body = reminder_text(kind, sub.lang, name=(x.player_name or '').split(' ')[0], coach=x.coach.name if x.coach else '',
                                time=format_clock(x.start_at), place=x.court_name or 'Alpago')
    if send(sub, title=title, body=body, url=f'/lessons/{x.token}'):
        if kind == 'lesson_1h':
            sub.reminder_1h_sent = True
        else:
            sub.reminder_15m_sent = True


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
