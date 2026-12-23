"""Reminders (courts and coach sessions), no-shows, and coach earnings.

    py tests/test_reminders_noshows_pay.py   (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'reminders_noshows.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.coach import Coach  # noqa: E402
from app.models.coach_training_request import CoachTrainingRequest as PR  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.coach_lesson import CoachLesson  # noqa: E402
from app.models.court_block import CourtBlock  # noqa: E402
from app.models.notification import Notification  # noqa: E402
from app.models.booking import Booking  # noqa: E402
from app.services import lesson_service as ls  # noqa: E402
from app.services import site_extras  # noqa: E402
from datetime import date, timedelta  # noqa: E402
import re  # noqa: E402
from app.services import site_content  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)
failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


class As:
    def __init__(self, user_id=None):
        self.client = app.test_client()
        if user_id:
            with self.client.session_transaction() as tx:
                tx['_user_id'] = str(user_id)
                tx['_fresh'] = True

    def _go(self, fn, *a, **kw):
        g.pop('_login_user', None)
        site_content.forget()
        rl._hits.clear()
        return fn(*a, **kw)

    def get(self, *a, **kw):
        return self._go(self.client.get, *a, **kw)

    def post(self, *a, **kw):
        return self._go(self.client.post, *a, **kw)


def fresh(pk):
    db.session.expire_all()
    return db.session.get(Coach, pk)




from datetime import datetime, time  # noqa: E402
from app.models.customer_push_subscription import CustomerPushSubscription as Sub  # noqa: E402
from app.models.expense import Expense  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.models.stadium import Stadium  # noqa: E402
from app.services import noshow, coach_pay  # noqa: E402
from app.services.reminder_scheduler import _remind_lesson, reminder_text  # noqa: E402


def text(r):
    return r.get_data(as_text=True)


def option(key, value):
    db.session.merge(SiteOption(key=key, value=str(value)))
    db.session.commit()
    site_content.forget()


def court_booking(phone, when, status='confirmed', name='Hana Court'):
    court = Stadium.query.filter_by(is_active=True).first()
    b = Booking(stadium_id=court.id, customer_name=name, customer_phone=phone, date=when.date(),
                start_time=time(when.hour), end_time=time((when.hour + 1) % 24), duration_hours=1,
                original_price=30000, final_price=30000, status=status, source='website')
    db.session.add(b)
    db.session.commit()
    return b


def session(coach, phone, start, status='confirmed', paid=0, price=50000, hours=1, name='Ali Session'):
    x = CoachLesson(coach_id=coach.id, day=start.date(), start_at=start, hours=hours, player_name=name, player_phone=phone,
                    price=price, status=status, paid_amount=paid, paid_at=datetime.now() if paid else None, source='admin')
    db.session.add(x)
    db.session.commit()
    return x


with app.app_context():
    s = Settings.query.first()
    s.module_training = True
    db.session.commit()
    boss = User.query.filter_by(role='super_admin').first()
    admin = As(boss.id)
    guest = As()
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    coach = Coach(name='Shvan Pay', status='available', is_active=True, takes_lessons=True, lesson_price=50000)
    db.session.add(coach)
    db.session.commit()

    print('\n== reminders: court bookings ==')
    b = court_booking('0750 111 2222', now + timedelta(days=1))
    sub = {'endpoint': 'https://push.example/abc', 'p256dh': 'k1', 'auth': 'a1'}
    r = guest.client.post('/booking/push/subscribe', json={**sub, 'booking_id': b.id, 'code': 'WRONG'})
    check(r.status_code == 404 and Sub.query.count() == 0, 'a wrong booking code cannot turn on reminders')
    r = guest.client.post('/booking/push/subscribe', json={**sub, 'booking_id': b.id, 'code': b.booking_code})
    row = Sub.query.filter_by(endpoint=sub['endpoint']).first()
    check(r.status_code == 200 and row and row.booking_id == b.id and row.customer_name == 'Hana Court', 'the right code turns them on')
    page = text(guest.get(f'/booking/confirmation/{b.id}?code={b.booking_code}'))
    check('data-rm' in page and 'Remind me' in page, 'the booking page has a "Remind me" button')
    t, body = reminder_text('court_1h', 'ar', name='Hana', place='Court 1', time='5:00 PM')
    check('Hana' in body and 'Court 1' in body and t, 'reminders are written in the guest\'s language')

    print('\n== reminders: coach sessions ==')
    x = session(coach, '0750 333 4444', datetime.now() + timedelta(minutes=60))
    r = guest.client.post(f'/lessons/{x.token}/remind', json=sub)
    db.session.expire_all()
    row = Sub.query.filter_by(endpoint=sub['endpoint']).first()
    check(r.status_code == 200 and row.coach_lesson_id == x.id and row.booking_id is None and not row.reminder_1h_sent,
          'a session page turns reminders on for that session (the latest one wins)')
    check('data-rm' in text(guest.get(f'/lessons/{x.token}')), 'the session page has the button')
    check(guest.client.post('/lessons/nope/remind', json=sub).status_code == 404, 'unknown session links are refused')
    sent = []
    _remind_lesson(row, datetime.now(), lambda s_, title, body, url: sent.append((title, body, url)) or True)
    check(sent and 'Shvan Pay' in sent[0][1] and sent[0][2] == f'/lessons/{x.token}' and row.reminder_1h_sent,
          'the 1-hour reminder names the coach and opens the session')
    sent.clear()
    _remind_lesson(row, datetime.now(), lambda *a, **k: sent.append(1) or True)
    check(not sent, 'and is sent only once')
    p = session(coach, '0750 333 4445', now + timedelta(minutes=60), status='pending')
    row.coach_lesson_id, row.reminder_1h_sent = p.id, False
    db.session.commit()
    _remind_lesson(row, datetime.now(), lambda *a, **k: sent.append(1) or True)
    check(not sent, 'sessions still waiting for confirmation are not reminded')
    tomorrow = session(coach, '0750 333 4446', now + timedelta(hours=20), name='Tomorrow Player')
    staff = text(admin.get('/admin/lessons'))
    check('Send a reminder' in staff and 'a%20reminder' in staff, 'staff get a WhatsApp reminder button for sessions coming up')

    print('\n== no-shows ==')
    phone = '0751 999 0000'
    past = court_booking(phone, now - timedelta(days=2), name='Late Larry')
    soon = court_booking(phone, now + timedelta(days=3), name='Late Larry')
    r = admin.client.post(f'/admin/api/booking/{soon.id}/status', json={'status': 'no_show'})
    check(r.status_code == 400, 'a booking that has not started cannot be a no-show')
    r = admin.client.post(f'/admin/api/booking/{past.id}/status', json={'status': 'no_show'})
    db.session.expire_all()
    check(r.status_code == 200 and db.session.get(Booking, past.id).status == 'no_show', 'staff mark a past booking a no-show')
    check(noshow.count('+964 751 999 0000') == 1, 'counted for the phone however it is written')
    detail = text(admin.get(f'/admin/booking/{past.id}'))
    check('1 no-show' in detail and 'undo no-show' in detail, 'the booking page shows the count and an undo')
    check('1 no-show' in text(admin.get('/admin/bookings')), 'the booking list flags the guest')
    gone = session(coach, phone, now - timedelta(days=1), name='Late Larry')
    admin.post(f'/admin/lessons/{gone.id}/status', data={'action': 'no_show'})
    check(noshow.count(phone) == 2, 'missed coach sessions count too')
    court = Stadium.query.filter_by(is_active=True, show_in_booking=True).first()
    day = (date.today() + timedelta(days=4)).isoformat()
    from app.utils.hours import venue_hours
    hour = [h for h in venue_hours(s) if h >= 14][0]
    r = guest.client.post('/booking/api/create-booking', json={'stadium_id': court.id, 'date': day, 'start_hour': hour, 'duration_hours': 1,
                          'customer_name': 'Late Larry', 'customer_phone': '0751-999-0000'})
    check(r.status_code == 403 and r.get_json().get('noshow') and 'WhatsApp' in r.get_json()['message'],
          'two no-shows: that phone cannot book a court online')
    cc = fresh(coach.id)
    cc.set_weekly_hours({(date.today() + timedelta(days=4)).weekday(): [hour]})
    db.session.commit()
    try:
        ls.book(fresh(coach.id), date.today() + timedelta(days=4), hour, 1, 'Late Larry', phone)
        check(False, 'nor a coach session')
    except ls.LessonError as exc:
        check('WhatsApp' in str(exc), 'nor a coach session')
    db.session.rollback()
    option('x_noshow_limit', 0)
    check(not noshow.blocked(phone), 'the block can be switched off (limit 0)')
    option('x_noshow_limit', 2)
    admin.client.post(f'/admin/api/booking/{past.id}/status', json={'status': 'completed'})
    db.session.expire_all()
    check(noshow.count(phone) == 1 and not noshow.blocked(phone), 'undoing a no-show lifts the block')
    r = guest.client.post('/booking/api/create-booking', json={'stadium_id': court.id, 'date': day, 'start_hour': hour, 'duration_hours': 1,
                          'customer_name': 'Late Larry', 'customer_phone': '0751 999 0000'})
    check((r.get_json() or {}).get('success'), 'and they can book online again')

    print('\n== coach earnings ==')
    admin.post(f'/admin/coaches/{coach.id}/lessons', data={'takes_lessons': '1', 'lesson_price': '50000', 'pay_mode': 'percent', 'pay_rate': '40'})
    c = fresh(coach.id)
    check(c.pay_mode == 'percent' and c.pay_rate == 40, 'staff set the coach\'s pay (40% of session money)')
    for x in CoachLesson.query.filter_by(coach_id=c.id).all():
        db.session.delete(x)
    db.session.commit()
    start = now.replace(hour=0) if now.hour >= 6 else now
    base = datetime.combine(date.today(), time(0))
    session(c, '0752 000 0001', base, status='completed', paid=50000)
    session(c, '0752 000 0002', base + timedelta(hours=1), status='completed', paid=50000)
    session(c, '0752 000 0003', base + timedelta(hours=2), status='confirmed', paid=0, hours=2, price=100000)
    session(c, '0752 000 0004', base + timedelta(hours=3), status='no_show')
    session(c, '0752 000 0005', base + timedelta(hours=4), status='cancelled', paid=0)
    _s, rows, totals = coach_pay.summary()
    r = next(r for r in rows if r['coach'].id == c.id)
    check(r['sessions'] == 3 and r['hours'] == 4 and r['no_shows'] == 1, 'sessions and hours taught (no-shows and cancelled left out)')
    check(r['collected'] == 100000 and r['unpaid'] == 100000, 'money received, and what players still owe')
    check(r['pay'] == 40000 and r['club'] == 60000 and r['owed'] == 40000, '40% to the coach, the rest to the club')
    page = text(admin.get('/admin/lessons/earnings'))
    check('Shvan Pay' in page and '40,000' in page and '60,000' in page, 'the earnings page shows it')
    admin.post('/admin/lessons/earnings/payout', data={'coach_id': c.id, 'month': f'{date.today():%Y-%m}', 'amount': '25,000', 'method': 'cash'})
    e = Expense.query.filter_by(category='coach_pay').first()
    check(e and e.amount == 25000 and e.reference_number == f'coach:{c.id}:{date.today():%Y-%m}', 'a payout is saved as a "Coach pay" expense')
    _s, rows, totals = coach_pay.summary()
    r = next(r for r in rows if r['coach'].id == c.id)
    check(r['paid_out'] == 25000 and r['owed'] == 15000, 'and the amount still owed goes down')
    c.pay_mode, c.pay_rate = 'hourly', 15000
    db.session.commit()
    _s, rows, totals = coach_pay.summary()
    r = next(r for r in rows if r['coach'].id == c.id)
    check(r['pay'] == 60000, 'per-hour pay: 4 hours x 15,000')
    last = (date.today().replace(day=1) - timedelta(days=1))
    check(admin.get(f'/admin/lessons/earnings?month={last:%Y-%m}').status_code == 200, 'earlier months open')
    check('Coach earnings' in text(admin.get('/admin/lessons')), 'linked from Coach sessions')

    for lang in ('ar', 'ku'):
        admin.get(f'/set-language/{lang}')
        for url in ('/admin/lessons/earnings', f'/admin/booking/{past.id}', '/admin/bookings', '/admin/lessons', f'/admin/coaches/{c.id}/lessons'):
            check(admin.get(url).status_code == 200, f'{lang} {url}')
    admin.get('/set-language/en')

print('\nFAILURES:', len(failures))
for f in failures:
    print(' -', f)
sys.exit(1 if failures else 0)
