"""Guests cancel, ask to cancel, or move their own booking from the confirmation page,
find a lost booking link, and staff accept or decline cancellation requests.

    py tests/test_guest_booking.py          (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, time, timedelta
from urllib.parse import unquote

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'guest_booking.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.booking import Booking  # noqa: E402
from app.models.customer_push_subscription import CustomerPushSubscription  # noqa: E402
from app.models.membership import Member  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.models.stadium import Stadium  # noqa: E402
from app.services import booking_changes as bc  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import push_service, site_content, site_extras  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []
admin_pushes = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


push_service.send_push_to_admins = lambda title, body, url='/': admin_pushes.append((title, body, url))
push_service.send_push_to_subscriptions = lambda subs, title, body, url='/': len(subs)


def fresh(pk):
    db.session.expire_all()
    return db.session.get(Booking, pk)


def option(key, value):
    db.session.merge(SiteOption(key=key, value=str(value)))
    db.session.commit()
    site_content.forget()


class As:
    def __init__(self, user_id=None):
        self.client = app.test_client()
        if user_id:
            with self.client.session_transaction() as tx:
                tx['_user_id'] = str(user_id)
                tx['_fresh'] = True

    def _fresh(self):
        g.pop('_login_user', None)
        site_content.forget()
        rl._hits.clear()

    def get(self, *a, **kw):
        self._fresh()
        return self.client.get(*a, **kw)

    def post(self, *a, **kw):
        self._fresh()
        return self.client.post(*a, **kw)


with app.app_context():
    s = Settings.query.first()
    s.opening_hour, s.closing_hour = 8, 23
    s.discount_percentage, s.discount_start_hour, s.discount_end_hour = 20, 8, 14
    s.module_members = True
    db.session.commit()
    for st in Stadium.query.all():
        st.is_active, st.show_in_booking, st.price_per_hour = True, True, 40000
    db.session.commit()
    courts = [c.id for c in bc.courts()][:2]
    if len(courts) < 2:
        c = Stadium(name='Test Court B', is_active=True, show_in_booking=True, price_per_hour=40000)
        db.session.add(c)
        db.session.commit()
        courts = [c.id for c in bc.courts()][:2]
    c1, c2 = courts
    admin_id = User.query.filter_by(role='super_admin').first().id
    boss, guest = As(admin_id), As()
    now = bc.venue_now()
    today = now.date()


def make(day, hour, status='confirmed', court=None, source='website', phone='0750 111 2233', price=40000):
    b = Booking(stadium_id=court or c1, customer_name='Sara Guest', customer_phone=phone, date=day,
                start_time=time(hour), end_time=time((hour + 1) % 24), duration_hours=1, original_price=price,
                final_price=price, status=status, source=source)
    db.session.add(b)
    db.session.commit()
    return b


def conf_url(b, **extra):
    q = '&'.join(f'{k}={v}' for k, v in extra.items())
    return f'/booking/confirmation/{b.id}?code={b.booking_code}' + ('&' + q if q else '')


with app.app_context():
    print('\n== the confirmation page offers the changes ==')
    far = today + timedelta(days=3)
    b = make(far, 18)
    page = guest.get(conf_url(b)).get_data(as_text=True)
    check('id="manage"' in page and 'Cancel this booking' in page, 'a confirmed booking 3 days ahead can be cancelled')
    check('Move to another time' in page, 'and moved')
    check('24 hours before' in page, 'the page says until when')
    _page = guest.get('/booking/').get_data(as_text=True)
    check('/booking/mine' in _page and ('See your bookings' in _page),
          'the booking page links to the guest\'s bookings (where a code opens them)')

    print('\n== only the booking code opens it ==')
    r = guest.post(f'/booking/manage/{b.id}/cancel', data={'code': 'ALP-WRONG1'})
    check(r.status_code == 404 and fresh(b.id).status == 'confirmed', 'a wrong code cannot cancel')
    r = guest.get(f'/booking/manage/{b.id}/times?code=nope&court={c1}&day={far}')
    check(r.status_code == 404, 'a wrong code cannot list times')

    print('\n== cancel in time ==')
    admin_pushes.clear()
    r = guest.post(f'/booking/manage/{b.id}/cancel', data={'code': b.booking_code, 'reason': 'Rain'})
    b = fresh(b.id)
    check(r.status_code == 302 and 'done=cancelled' in r.headers['Location'], 'cancelled, back to the page')
    check(b.status == 'cancelled' and 'Cancelled by the guest online. Reason: Rain' in (b.notes or ''), 'status and note')
    check(any('cancelled by the guest' in t.lower() for t, _b, _u in admin_pushes), 'staff are told')
    page = guest.get(conf_url(b, done='cancelled')).get_data(as_text=True)
    check('Your booking is cancelled.' in page and '>Cancel this booking</button>' not in page, 'the page confirms it, no more buttons')
    r = guest.post(f'/booking/manage/{b.id}/cancel', data={'code': b.booking_code})
    check('err=ws_mng_err_cannot' in r.headers.get('Location', ''), 'a cancelled booking cannot be cancelled again')

    print('\n== a booking waiting for approval can be withdrawn at any time ==')
    soon = now + timedelta(hours=3)
    p = make(soon.date(), soon.hour, status='pending', court=c2)
    page = guest.get(conf_url(p)).get_data(as_text=True)
    check('still waiting for approval' in page, 'the page says so')
    guest.post(f'/booking/manage/{p.id}/cancel', data={'code': p.booking_code})
    check(fresh(p.id).status == 'cancelled', 'withdrawn 3 hours before')

    print('\n== too late: the guest sends a request, staff decide ==')
    late = make(soon.date(), soon.hour, court=c1)
    page = guest.get(conf_url(late)).get_data(as_text=True)
    check('>Ask to cancel</button>' in page and '>Cancel this booking</button>' not in page, 'within 24 hours only a request is offered')
    check('too close to the start' in page, 'and moving is too late')
    admin_pushes.clear()
    r = guest.post(f'/booking/manage/{late.id}/cancel', data={'code': late.booking_code, 'reason': 'Sick'})
    late = fresh(late.id)
    check('done=requested' in r.headers['Location'] and late.status == 'pending_cancel', 'the request is sent')
    check(any(t == 'Cancellation request' for t, _b, _u in admin_pushes), 'staff get a push')
    page = guest.get(conf_url(late)).get_data(as_text=True)
    check('Keep my booking' in page, 'the guest can take the request back')
    guest.post(f'/booking/manage/{late.id}/keep', data={'code': late.booking_code})
    check(fresh(late.id).status == 'confirmed', 'kept')
    guest.post(f'/booking/manage/{late.id}/cancel', data={'code': late.booking_code})
    check(fresh(late.id).status == 'pending_cancel', 'asked again')

    pend = boss.get('/admin/pending-bookings').get_data(as_text=True)
    check('Cancel requests' in pend and late.booking_code in pend, 'the pending page lists cancel requests')
    detail = boss.get(f'/admin/booking/{late.id}').get_data(as_text=True)
    check('Accept: cancel the booking' in detail and 'Decline: keep the booking' in detail, 'the booking shows accept and decline')
    lst = boss.get('/admin/bookings?status=pending_cancel').get_data(as_text=True)
    check('Cancel request</span>' in lst and f'/admin/booking/{late.id}"' in lst and f'/admin/booking/{b.id}"' not in lst,
          'the bookings list filters cancel requests')

    r = boss.post(f'/admin/api/booking/{late.id}/status', json={'status': 'confirmed'})
    data = r.get_json()
    check(fresh(late.id).status == 'confirmed' and 'stays booked' in unquote(data.get('whatsapp_url') or ''),
          'decline: kept, and the WhatsApp text says so')
    guest.post(f'/booking/manage/{late.id}/cancel', data={'code': late.booking_code})
    r = boss.post(f'/admin/api/booking/{late.id}/status', json={'status': 'cancelled'})
    data = r.get_json()
    check(fresh(late.id).status == 'cancelled' and 'as you asked' in unquote(data.get('whatsapp_url') or ''),
          'accept: cancelled, and the WhatsApp text says so')

    print('\n== card credit goes back ==')
    m = ms.sell_card('Card Guest', '0750 222 3344', topup=200000)
    before = float(m.balance)
    cb = ms.book_with_card(m, db.session.get(Stadium, c2), today + timedelta(days=4), 18, 1)
    paid = float(cb.paid_from_credit)
    check(paid > 0 and float(db.session.get(Member, m.id).balance) < before, 'booked from the card')
    page = guest.get(conf_url(cb)).get_data(as_text=True)
    check('goes back to the card you paid with' in page, 'the page says the money goes back')
    check('only times with the same price' in page, 'moving a paid booking keeps the price')

    print('\n== a paid booking only moves to a time with the same price ==')
    r = guest.get(f'/booking/manage/{cb.id}/times?code={cb.booking_code}&court={c2}&day={today + timedelta(days=4)}')
    hours = [h['hour'] for h in r.get_json()['hours']]
    check(hours and all(h >= 14 for h in hours), 'quiet-hour (cheaper) times are not offered')
    check(18 not in hours, 'its own time is not offered')
    r = guest.post(f'/booking/manage/{cb.id}/move', data={'code': cb.booking_code, 'court': c2,
                                                         'day': (today + timedelta(days=4)).isoformat(), 'hour': 10})
    check('err=ws_mng_err_taken' in r.headers['Location'] and fresh(cb.id).start_time == time(18), 'a cheaper time is refused')

    guest.post(f'/booking/manage/{cb.id}/cancel', data={'code': cb.booking_code})
    cb = fresh(cb.id)
    check(cb.status == 'cancelled' and float(cb.paid_from_credit or 0) == 0, 'cancelled')
    check(abs(float(db.session.get(Member, m.id).balance) - before) < 0.01, 'the credit is back on the card')

    print('\n== move ==')
    option('x_guest_moves', 2)
    day = today + timedelta(days=5)
    mv = make(day, 18, court=c1)
    blocker = make(day + timedelta(days=1), 20, court=c2, phone='0750 999 0000')
    sub = CustomerPushSubscription(endpoint='https://push.example/mv', p256dh='k', auth='a', booking_id=mv.id,
                                   customer_name='Sara', reminder_1h_sent=True, reminder_15m_sent=True)
    db.session.add(sub)
    db.session.commit()
    r = guest.get(f'/booking/manage/{mv.id}/times?code={mv.booking_code}&court={c2}&day={day + timedelta(days=1)}')
    hours = [h['hour'] for h in r.get_json()['hours']]
    check(20 not in hours and 21 in hours and 9 in hours, 'taken times are left out, unpaid bookings see every free time')
    r = guest.post(f'/booking/manage/{mv.id}/move', data={'code': mv.booking_code, 'court': c2,
                                                         'day': (day + timedelta(days=1)).isoformat(), 'hour': 20})
    check('err=ws_mng_err_taken' in r.headers['Location'] and fresh(mv.id).stadium_id == c1, 'a taken time is refused')
    admin_pushes.clear()
    r = guest.post(f'/booking/manage/{mv.id}/move', data={'code': mv.booking_code, 'court': c2,
                                                         'day': (day + timedelta(days=1)).isoformat(), 'hour': 9})
    mv = fresh(mv.id)
    check('done=moved' in r.headers['Location'], 'moved, back to the page')
    check(mv.stadium_id == c2 and mv.date == day + timedelta(days=1) and mv.start_time == time(9) and mv.end_time == time(10),
          'court, day and time changed')
    check(mv.final_price == 32000 and mv.discount_percentage == 20, 'an unpaid booking takes the new time\'s price')
    check(mv.move_count == 1 and 'Moved by the guest from' in (mv.notes or ''), 'counted, with a note')
    check(mv.status == 'confirmed', 'still confirmed')
    s2 = db.session.get(CustomerPushSubscription, sub.id)
    check(not s2.reminder_1h_sent and not s2.reminder_15m_sent, 'reminders go out again for the new time')
    check(any('moved' in t.lower() for t, _b, _u in admin_pushes), 'staff are told')
    check(bc.options(mv)['moves_left'] == 1, 'one move left')

    option('x_guest_moves', 1)
    page = guest.get(conf_url(mv)).get_data(as_text=True)
    check('cannot be moved online again' in page, 'after the limit, no more moves')
    r = guest.post(f'/booking/manage/{mv.id}/move', data={'code': mv.booking_code, 'court': c1,
                                                         'day': (day + timedelta(days=1)).isoformat(), 'hour': 11})
    check('err=ws_mng_err_cannot' in r.headers['Location'] and fresh(mv.id).start_time == time(9), 'the server refuses it too')
    option('x_guest_moves', 2)

    r = guest.get(f'/booking/manage/{mv.id}/times?code={mv.booking_code}&court={c1}&day={today + timedelta(days=30)}')
    check(r.get_json()['hours'] == [], 'no times beyond the booking window')

    print('\n== who may not change online ==')
    ad = make(today + timedelta(days=6), 18, source='admin')
    o = bc.options(ad)
    check(o['cancel'] and not o['move'] and o['move_why'] == 'ws_mng_move_club', 'a booking made by staff: cancel yes, move via the club')
    tp = make(today + timedelta(days=6), 19, source='tapane')
    check(not any(bc.options(tp)[k] for k in ('cancel', 'request', 'move')), 'an external (Tapane) booking: nothing')
    past = make(today - timedelta(days=1), 18)
    check(not any(bc.options(past)[k] for k in ('cancel', 'request', 'move')), 'a booking in the past: nothing')

    option('x_guest_manage_on', 0)
    off = make(today + timedelta(days=7), 18)
    page = guest.get(conf_url(off)).get_data(as_text=True)
    check('id="manage"' not in page, 'switched off: no panel')
    r = guest.post(f'/booking/manage/{off.id}/cancel', data={'code': off.booking_code})
    check(fresh(off.id).status == 'confirmed', 'switched off: the server refuses too')
    check('Booked already?' not in guest.get('/booking/').get_data(as_text=True), 'switched off: no link on the booking page')
    option('x_guest_manage_on', 1)

    print('\n== find your booking ==')
    fb = make(today + timedelta(days=8), 18, phone='+964 750 123 4567')
    r = guest.post('/booking/find', data={'code': fb.booking_code, 'phone': '4567'})
    check(r.status_code == 302 and f'/booking/confirmation/{fb.id}?code={fb.booking_code}' in r.headers['Location'],
          'the code and the last 4 phone digits open it')
    r = guest.post('/booking/find', data={'code': fb.booking_code.replace('ALP-', '').lower(), 'phone': '0750 123 4567'})
    check(r.status_code == 302, 'the code without ALP- and the full phone work too')
    r = guest.post('/booking/find', data={'code': fb.booking_code, 'phone': '9999'})
    check(r.status_code == 200 and 'could not find a booking' in r.get_data(as_text=True), 'a wrong phone is refused')
    check('no-store' in r.headers.get('Cache-Control', ''), 'the page is not cached')

    print('\n== the admin still gives card credit back when staff cancel ==')
    cb2 = ms.book_with_card(db.session.get(Member, m.id), db.session.get(Stadium, c1), today + timedelta(days=9), 18, 1)
    bal = float(db.session.get(Member, m.id).balance)
    boss.post(f'/admin/api/booking/{cb2.id}/status', json={'status': 'cancelled'})
    db.session.expire_all()
    check(float(db.session.get(Member, m.id).balance) > bal, 'staff cancel: the credit is back')

    for lang in ('en', 'ar', 'ku'):
        guest.get(f'/set-language/{lang}')
        x = make(today + timedelta(days=10), 18)
        r = guest.get(conf_url(x))
        check(r.status_code == 200 and 'id="manage"' in r.get_data(as_text=True), f'the panel renders in {lang}')
        check(guest.get('/booking/find').status_code == 200, f'the find page renders in {lang}')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
