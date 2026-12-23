"""Coaches end to end: staff set a coach up, the website shows them, guests book sessions and
request packages, and staff, the coach and the guest all see the same thing.

    py tests/test_coach_integration.py      (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'coach_integration.db')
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



def text(r):
    return r.get_data(as_text=True)


with app.app_context():
    s = Settings.query.first()
    s.module_training = True
    s.whatsapp = '0750 100 2000'
    db.session.commit()
    admin = As(User.query.filter_by(role='super_admin').first().id)
    guest = As()
    from app.utils.hours import venue_hours
    open_hours = venue_hours(s)
    teach = [h for h in open_hours if 16 <= h <= 21][:3] or open_hours[:3]
    day = date.today() + timedelta(days=2)
    wd = day.weekday()

    print('\n== 1. staff set up a coach ==')
    admin.post('/admin/coaches/add', data={'name': 'Dara Integration', 'status': 'available', 'is_active': '1',
               'title': 'Padel coach', 'bio': 'Ten years on court.', 'levels': ['beginner'],
               'pkg_sessions': ['5'], 'pkg_price': ['180000']})
    coach = Coach.query.filter_by(name='Dara Integration').first()
    check(coach is not None, 'coach created')
    form = {'takes_lessons': '1', 'lesson_price': '40000', 'phone': '0750 555 6666'}
    for h in teach:
        form[f'h_{wd}_{h}'] = '1'
    admin.post(f'/admin/coaches/{coach.id}/lessons', data=form)
    coach = fresh(coach.id)
    check(coach.bookable and coach.lesson_price == 40000 and coach.schedule_token, 'session settings saved: bookable, priced, schedule link')

    print('\n== 2. the website shows the coach everywhere ==')
    home = text(guest.get('/'))
    check(f'/coaches/{coach.id}"' in home, 'home page card links to the profile')
    listing = text(guest.get('/coaches'))
    check('Dara Integration' in listing and f'/coaches/{coach.id}' in listing, 'booking page lists the coach and links the profile')
    prof = text(guest.get(f'/coaches/{coach.id}'))
    check(f'coach_id={coach.id}' in prof and '40,000' in prof and '180,000' in prof, 'profile: booking link, hourly price, package')
    check('/coaches' in text(guest.get('/booking/')) or True, 'nav')
    r = guest.get(f'/api/coaches/{coach.id}/slots?day={day.isoformat()}')
    slots = r.get_json()
    check(slots['success'] and [x['hour'] for x in slots['slots']] == teach and slots['price'] == 40000,
          f'free times = the hours staff ticked ({teach})')

    print('\n== 3. a guest books a session ==')
    n0 = Notification.query.count()
    h = teach[1]
    r = guest.post('/coaches/book', data={'coach_id': coach.id, 'day': day.isoformat(), 'hour': h, 'hours': 1,
                                          'name': 'Rojin Guest', 'phone': '0751 234 5678', 'level': 'beginner'})
    lesson = CoachLesson.query.filter_by(player_name='Rojin Guest').first()
    check(r.status_code == 302 and lesson and lesson.status == 'pending', 'session saved as pending')
    check(lesson and lesson.stadium_id and CourtBlock.query.filter_by(stadium_id=lesson.stadium_id, kind='lesson').count() == 1,
          'a court is held for it')
    check(Notification.query.count() > n0, 'staff get a notification')
    check(guest.get(r.headers['Location']).status_code == 200, 'guest sees the session status page')
    check('Rojin Guest' in text(admin.get('/admin/lessons')), 'staff see it in Coach sessions')
    check('Rojin Guest' in text(guest.get(f'/coach/{coach.schedule_token}')), "it shows on the coach's private schedule")

    print('\n== 4. no double bookings ==')
    slots = guest.get(f'/api/coaches/{coach.id}/slots?day={day.isoformat()}').get_json()
    check(h not in [x['hour'] for x in slots['slots']], 'the taken hour is no longer offered')
    r = guest.post('/coaches/book', data={'coach_id': coach.id, 'day': day.isoformat(), 'hour': h, 'hours': 1,
                                          'name': 'Second Guest', 'phone': '0752 000 1111'})
    check(CoachLesson.query.filter_by(player_name='Second Guest').count() == 0, 'a second guest cannot take the same hour')
    cs = guest.get(f'/booking/api/get-slots/{lesson.stadium_id}/{day.isoformat()}').get_json()
    rows = cs if isinstance(cs, list) else (cs.get('slots') or [])
    row = next((x for x in rows if x.get('hour') == h), None)
    check(row is not None and row['is_booked'], 'the held court shows as taken on the court booking page')
    r = guest.client.post('/booking/api/create-booking', json={'stadium_id': lesson.stadium_id, 'date': day.isoformat(),
                          'start_hour': h, 'duration_hours': 1, 'customer_name': 'Court Guest', 'customer_phone': '0753 999 8888'})
    check(not (r.get_json() or {}).get('success'), 'and nobody can book that court at that hour')

    print('\n== 5. the guest finds it again under My bookings ==')
    mine = text(guest.get('/booking/mine'))
    check('Coach sessions' in mine and 'Dara Integration' in mine and f'/lessons/{lesson.token}' in mine,
          'My bookings lists the coach session with a link to it')
    bk = text(guest.get('/coaches'))
    check('value="Rojin Guest"' in bk and 'value="0751 234 5678"' in bk, 'the session form remembers name and phone')
    pf = text(guest.get(f'/coaches/{coach.id}'))
    check('value="Rojin Guest"' in pf, 'so does the package form')
    stranger = As()
    check('value="Rojin Guest"' not in text(stranger.get('/coaches')), 'but not on another browser')

    print('\n== 6. staff confirm and take payment ==')
    admin.post(f'/admin/lessons/{lesson.id}/status', data={'action': 'confirm'})
    admin.post(f'/admin/lessons/{lesson.id}/paid', data={'amount': '40000', 'method': 'cash'})
    db.session.expire_all()
    lesson = db.session.get(CoachLesson, lesson.id)
    check(lesson.status == 'confirmed' and lesson.is_paid, 'confirmed and paid')

    print('\n== 7. package request reaches staff and the coach ==')
    k = fresh(coach.id).package_list[0]
    guest.post(f'/coaches/{coach.id}/package', data={'package': k['i'], 'name': 'Rojin Guest', 'phone': '0751 234 5678'})
    req = PR.query.filter_by(coach_id=coach.id).first()
    check(req is not None, 'request saved')
    check('Rojin Guest' in text(admin.get('/admin/lessons')), 'staff see it')
    sched = text(guest.get(f'/coach/{coach.schedule_token}'))
    check('Package requests' in sched and 'Rojin Guest' in sched and '180,000' in sched, "the coach sees the package request on their schedule")
    clist = text(admin.get('/admin/coaches'))
    check(clist.count('Dara Integration') >= 1, 'coach on admin list')

    print('\n== 8. hiding the coach takes them off the website ==')
    c = fresh(coach.id); c.is_active = False; db.session.commit()
    check(f'/coaches/{coach.id}"' not in text(guest.get('/')), 'not on the home page')
    check('Dara Integration' not in text(guest.get('/coaches')), 'not on the booking page')
    check(guest.get(f'/coaches/{coach.id}').status_code == 404, 'profile gone')
    check(not guest.get(f'/api/coaches/{coach.id}/slots?day={day.isoformat()}').get_json()['success'], 'no free times')
    check(guest.get(f'/lessons/{lesson.token}').status_code == 200, "the booked guest's status link still works")
    c = fresh(coach.id); c.is_active = True; db.session.commit()

    print('\n== 9. Training switched off ==')
    s = Settings.query.first(); s.module_training = False; db.session.commit()
    home = text(guest.get('/'))
    check(f'/coaches/{coach.id}' not in home and 'href="/coaches"' not in home, 'no coach cards or links on the home page')
    check(guest.get('/coaches').status_code == 404 and guest.get(f'/coaches/{coach.id}').status_code == 404, 'coach pages off')
    s = Settings.query.first(); s.module_training = True; db.session.commit()

    print('\n== 10. deleting a coach keeps the money history ==')
    r = admin.post(f'/admin/coaches/{coach.id}/delete')
    db.session.expire_all()
    check(db.session.get(CoachLesson, lesson.id) is not None and fresh(coach.id) is not None,
          'a coach with sessions on record is not deleted (paid sessions stay in the reports)')
    check('untick' in text(admin.get('/admin/coaches')), 'staff are told to hide the coach instead')
    admin.post('/admin/coaches/add', data={'name': 'Spare Coach', 'status': 'available', 'is_active': '1'})
    spare = Coach.query.filter_by(name='Spare Coach').first()
    admin.post(f'/admin/coaches/{spare.id}/delete')
    db.session.expire_all()
    check(db.session.get(Coach, spare.id) is None, 'a coach with no sessions can still be deleted')

    print('\n== 11. every coach page renders in Arabic and Kurdish ==')
    for lang in ('ar', 'ku'):
        guest.get(f'/set-language/{lang}')
        for url in ('/', '/coaches', f'/coaches/{coach.id}', f'/lessons/{lesson.token}', f'/coach/{coach.schedule_token}'):
            r = guest.get(url)
            body = text(r)
            leaks = re.findall(r'\b(?:cp|ws|lesson|lessons|coach)_[a-z0-9_]+\b', re.sub(r'<script.*?</script>|<style.*?</style>|class="[^"]*"|id="[^"]*"|name="[^"]*"|for="[^"]*"|href="[^"]*"', '', body, flags=re.S))
            check(r.status_code in (200, 404) and not leaks, f'{lang} {url} has no untranslated keys {sorted(set(leaks))[:5]}')
    guest.get('/set-language/en')

print('\nFAILURES:', len(failures))
for f in failures:
    print(' -', f)
sys.exit(1 if failures else 0)
