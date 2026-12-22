"""My bookings: a guest sees all their bookings on the phone they booked with, without an account.

    py tests/test_guest_history.py          (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import time, timedelta

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'guest_history.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models.booking import Booking  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.models.stadium import Stadium  # noqa: E402
from app.services import booking_changes as bc  # noqa: E402
from app.services import guest_history as gh  # noqa: E402
from app.services import push_service, site_content  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)
push_service.send_push_to_admins = lambda *a, **kw: None

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def option(key, value):
    db.session.merge(SiteOption(key=key, value=str(value)))
    db.session.commit()
    site_content.forget()


class Browser:
    def __init__(self):
        self.client = app.test_client()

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

    def remembered(self):
        c = self.client.get_cookie(gh.COOKIE)
        return c.value if c else None


with app.app_context():
    s = Settings.query.first()
    s.opening_hour, s.closing_hour = 8, 23
    db.session.commit()
    for st in Stadium.query.all():
        st.is_active, st.show_in_booking, st.price_per_hour = True, True, 40000
    db.session.commit()
    court = bc.courts()[0]
    now = bc.venue_now()
    today = now.date()


def make(day, hour, status='confirmed', phone='0750 111 2233', name='Sara Guest', source='website'):
    b = Booking(stadium_id=court.id, customer_name=name, customer_phone=phone, date=day, start_time=time(hour),
                end_time=time((hour + 1) % 24), duration_hours=1, original_price=40000, final_price=40000,
                status=status, source=source)
    db.session.add(b)
    db.session.commit()
    return b


with app.app_context():
    print('\n== phone numbers ==')
    check(gh.phone_key('0750 111 2233') == gh.phone_key('+964 750 111 2233') == gh.phone_key('750-111-2233'),
          'the same phone written three ways is one guest')
    check(gh.phone_key('12') is None, 'a too-short number is not a phone')

    soon = make(today + timedelta(days=2), 18)
    later = make(today + timedelta(days=5), 20, status='pending')
    played = make(today - timedelta(days=10), 19, status='completed')
    played2 = make(today - timedelta(days=3), 17, status='completed', phone='+964 750 111 2233', source='admin')
    cancelled = make(today - timedelta(days=1), 16, status='cancelled')
    other = make(today + timedelta(days=2), 21, phone='0770 999 8877', name='Someone Else')

    print('\n== not remembered yet ==')
    guest = Browser()
    r = guest.get('/booking/mine')
    html = r.get_data(as_text=True)
    check(r.status_code == 200 and 'Show my bookings' in html and 'Sara' not in html, 'the page asks for a booking code')
    check(r.headers.get('Cache-Control') == 'no-store', 'and is never cached')
    r = guest.post('/booking/mine', data={'code': soon.booking_code, 'phone': '0000'})
    check(r.status_code == 200 and 'could not find' in r.get_data(as_text=True) and not guest.remembered(),
          'a wrong phone is refused and nothing is remembered')
    r = guest.post('/booking/mine', data={'code': soon.booking_code, 'phone': '2233'})
    check(r.status_code == 302 and guest.remembered(), 'the right code and last 4 digits remember this phone')

    print('\n== the list ==')
    html = guest.get('/booking/mine').get_data(as_text=True)
    check('Your bookings, Sara' in html, 'it greets the guest')
    for b, label in ((soon, 'the next booking'), (later, 'a pending one'), (played, 'one played'),
                     (played2, 'one made at the counter with +964'), (cancelled, 'a cancelled one')):
        check(f'/booking/confirmation/{b.id}?code={b.booking_code}' in html, f'{label} is listed with its private link')
    check(f'/booking/confirmation/{other.id}' not in html and 'Someone Else' not in html, "another guest's booking is not")
    check(html.index(f'/confirmation/{soon.id}?') < html.index(f'/confirmation/{later.id}?') < html.index(f'/confirmation/{played2.id}?'),
          'coming up first, soonest first, then the past newest first')
    data = gh.history(gh.phone_key('0750 111 2233'))
    check(data['games'] == 2 and data['hours'] == 2 and data['favourite'] == court.name, 'games, hours and favourite court')
    check('Book again' in html and f'court={court.id}' in html, 'a played booking can be booked again')

    print('\n== the booking form remembers them ==')
    html = guest.get('/booking/').get_data(as_text=True)
    check('value="Sara Guest"' in html and 'value="0750 111 2233"' in html, 'name and phone are filled in')
    check('Welcome back, Sara' in html and '/booking/mine' in html, 'with a link to their bookings')
    check('value="Sara Guest"' not in Browser().get('/booking/').get_data(as_text=True), 'a new visitor gets an empty form')

    print('\n== remembered without typing anything ==')
    linked = Browser()
    linked.get(f'/booking/confirmation/{soon.id}?code={soon.booking_code}')
    check(linked.remembered(), 'opening their booking link remembers them')
    wrong = Browser()
    wrong.get(f'/booking/confirmation/{soon.id}?code=ALP-WRONG1')
    check(not wrong.remembered(), 'a wrong code does not')

    booker = Browser()
    day = today + timedelta(days=3)
    r = booker.post('/booking/api/create-booking', json={
        'stadium_id': court.id, 'date': day.isoformat(), 'start_hour': 10, 'duration_hours': 1,
        'customer_name': 'Sara Guest', 'customer_phone': '07501112233'})
    check(r.status_code == 201 and booker.remembered(), 'booking on this phone remembers them')
    new_id = r.get_json()['booking_id']
    check(f'/booking/confirmation/{new_id}?' in booker.get('/booking/mine').get_data(as_text=True),
          'and the new booking is in the list with the older ones')

    print('\n== forgetting ==')
    r = guest.post('/booking/mine/forget')
    check(r.status_code == 302 and not guest.remembered(), '"Not you?" forgets this phone')
    html = guest.get('/booking/mine?forgot=1').get_data(as_text=True)
    check('Show my bookings' in html and 'no longer shows' in html, 'and asks again')
    guest.client.set_cookie(gh.COOKIE, 'not-a-real-token')
    check('Show my bookings' in guest.get('/booking/mine').get_data(as_text=True), 'a forged cookie is ignored')

    print('\n== languages and switch ==')
    for lang in ('ar', 'ku'):
        linked.get(f'/set-language/{lang}')
        check(linked.get('/booking/mine').status_code == 200, f'the page renders in {lang}')
    linked.get('/set-language/en')
    option('x_guest_history_on', '0')
    check(linked.get('/booking/mine').status_code == 404, 'switched off: no page')
    check('/booking/mine' not in linked.get('/booking/').get_data(as_text=True), 'and no link on the booking page')
    option('x_guest_history_on', '1')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
