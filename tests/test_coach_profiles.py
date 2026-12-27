"""Coach profile pages: the public page per coach, and the fields staff fill in.

    py tests/test_coach_profiles.py          (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'coach_profiles.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.coach import Coach  # noqa: E402
from app.models.coach_training_request import CoachTrainingRequest as PR  # noqa: E402
from app.models.settings import Settings  # noqa: E402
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


with app.app_context():
    Settings.query.first().module_training = True
    db.session.commit()
    admin = As(User.query.filter_by(role='super_admin').first().id)
    guest = As()

    print('\n== staff fill in the profile ==')
    r = admin.post('/admin/coaches/add', data={
        'name': 'Karwan Ahmed', 'status': 'available', 'is_active': '1', 'bio': 'Coaching since 2017.\nLoves the basics.',
        'title': 'Head coach', 'years_experience': '9', 'levels': ['beginner', 'advanced', 'nonsense'],
        'languages': 'Kurdish, Arabic', 'specialties': 'Bandeja\n\n  - Wall play  \nTactics', 'instagram': 'https://instagram.com/karwan.padel/'})
    check(r.status_code == 302, 'a coach with a profile is added')
    k = Coach.query.filter_by(name='Karwan Ahmed').first()
    check(k.title == 'Head coach' and k.years_experience == 9 and k.languages == 'Kurdish, Arabic', 'title, years and languages saved')
    check(k.level_list == ['beginner', 'advanced'], 'only real levels are kept, in order')
    check(k.specialty_list == ['Bandeja', 'Wall play', 'Tactics'], 'specialties: one per line, blanks and dashes dropped')
    check(k.instagram == 'karwan.padel', 'an Instagram link is cut down to the handle')
    admin.post(f'/admin/coaches/{k.id}/edit', data={'name': 'Karwan Ahmed', 'status': 'available', 'is_active': '1',
               'years_experience': '-3', 'instagram': 'not a handle!'})
    k = fresh(k.id)
    check(k.years_experience is None and k.instagram is None and k.title is None and k.levels is None,
          'clearing the fields or typing nonsense leaves them empty')
    admin.post(f'/admin/coaches/{k.id}/edit', data={'name': 'Karwan Ahmed', 'status': 'available', 'is_active': '1',
               'bio': 'Coaching since 2017.', 'title': 'Head coach', 'years_experience': '9', 'levels': ['beginner'],
               'specialties': 'Bandeja', 'instagram': '@karwan.padel'})
    k = fresh(k.id)
    k.lesson_price, k.takes_lessons = 35000, True
    k.set_weekly_hours({0: [16, 17, 18], 5: [10, 11]})
    db.session.commit()
    page = admin.get('/admin/coaches').get_data(as_text=True)
    check(f'/coaches/{k.id}' in page and 'Profile page' in page, 'the admin list and form link to the profile')

    print('\n== the public page ==')
    r = guest.get(f'/coaches/{k.id}')
    html = r.get_data(as_text=True)
    check(r.status_code == 200 and 'Karwan Ahmed' in html and 'Head coach' in html, 'the profile opens for guests')
    for bit, label in (('9+', 'years'), ('35,000', 'price'), ('Beginners', 'levels'), ('Bandeja', 'specialties'),
                       ('Coaching since 2017.', 'bio'), ('instagram.com/karwan.padel', 'Instagram'),
                       (f'/coaches?coach_id={k.id}', 'a booking button for this coach'), ('4:00 PM', 'teaching hours')):
        check(bit in html, f'it shows the {label}')
    check('Sessions given here' not in html, 'the sessions count stays hidden until there are a few')

    soon = Coach(name='Lana Hassan', status='coming_soon', is_active=True)
    hidden = Coach(name='Old Coach', status='available', is_active=False)
    db.session.add_all([soon, hidden])
    db.session.commit()
    html = guest.get(f'/coaches/{soon.id}').get_data(as_text=True)
    check('starts coaching here soon' in html and f'/coaches?coach_id={soon.id}' not in html, 'a coming-soon coach has no booking button')
    check(f'/coaches/{k.id}' in html, 'and links to the other coaches')
    check(guest.get(f'/coaches/{hidden.id}').status_code == 404, 'a hidden coach has no page')
    check(guest.get('/coaches/999999').status_code == 404, 'an unknown coach has no page')
    check(f'/coaches/{hidden.id}' not in guest.get(f'/coaches/{k.id}').get_data(as_text=True), 'hidden coaches are not listed')
    check(f'/coaches/{k.id}' in guest.get('/coaches').get_data(as_text=True), 'the booking page links to the profile')
    quiet = Coach(name='Rebin Off', status='available', is_active=True, takes_lessons=False)
    db.session.add(quiet)
    db.session.commit()
    page = guest.get('/coaches').get_data(as_text=True)
    check('Rebin Off' in page and 'Not available now' in page and f'/coaches/{quiet.id}' in page,
          'every active coach has a card on the Academy page, with "Not available now" if they cannot be booked')
    quiet.is_active = False
    db.session.commit()
    check('Rebin Off' not in guest.get('/coaches').get_data(as_text=True), 'hidden coaches do not appear')

    print('\n== packages ==')
    admin.post(f'/admin/coaches/{k.id}/edit', data={'name': 'Karwan Ahmed', 'status': 'available', 'is_active': '1',
               'title': 'Head coach', 'bio': 'Coaching since 2017.',
               'pkg_sessions': ['6', '1', '10', '', '0'], 'pkg_price': ['200,000', '35000', '300000', '5000', '9']})
    k = fresh(k.id)
    pk = k.package_list
    check([(p['sessions'], p['price']) for p in pk] == [(1, 35000), (6, 200000), (10, 300000)],
          'packages saved, empty or broken rows dropped, fewest sessions first')
    check([p['save'] for p in pk] == [0, 10000, 50000] and [p['best'] for p in pk] == [False, False, True],
          'savings worked out from the hourly price; the cheapest per session is "best value"')
    html = guest.get(f'/coaches/{k.id}').get_data(as_text=True)
    check('Training packages' in html and 'Best value' in html and 'Save 50,000 IQD' in html, 'the page shows the packages')
    check('wa.me/' in html and 'Karwan' in html, 'and a WhatsApp button with a message about the coach')
    ten = next(p for p in pk if p['sessions'] == 10)
    url = f'/coaches/{k.id}/package'
    r = guest.post(url, data={'package': ten['i'], 'name': 'Sara', 'phone': '12'})
    check(r.status_code == 302 and 'err=details' in r.headers['Location'] and PR.query.count() == 0, 'a request without a phone is refused')
    r = guest.post(url, data={'package': 99, 'name': 'Sara', 'phone': '0750 222 3344'})
    check('err=package' in r.headers['Location'] and PR.query.count() == 0, 'an unknown package is refused')
    r = guest.post(url, data={'package': ten['i'], 'name': 'Sara', 'phone': '0750 222 3344', 'website': 'spam'})
    check(PR.query.count() == 0, 'bots filling the hidden field are ignored')
    r = guest.post(url, data={'package': ten['i'], 'name': 'Sara Test', 'phone': '0750 222 3344', 'level': 'beginner'})
    req = PR.query.first()
    check(r.status_code == 302 and 'sent=1' in r.headers['Location'] and req and req.package_sessions == 10
          and req.package_price == 300000 and req.level == 'beginner' and req.status == 'new', 'a package request is saved')
    check('Request sent' in guest.get(r.headers['Location']).get_data(as_text=True), 'the guest sees it was sent')
    page = admin.get('/admin/lessons').get_data(as_text=True)
    check('Package requests' in page and 'Sara Test' in page and 'wa.me/9647502223344' in page, 'staff see it under Coach sessions')
    admin.post(f'/admin/lessons/packages/{req.id}')
    db.session.expire_all()
    check(db.session.get(PR, req.id).status == 'done' and 'Sara Test' not in admin.get('/admin/lessons').get_data(as_text=True),
          '"Done" takes it off the list')
    admin.post(f'/admin/lessons/packages/{req.id}', data={'action': 'delete'})
    db.session.expire_all()
    check(db.session.get(PR, req.id) is None, 'and it can be deleted')
    check(guest.post(f'/coaches/{hidden.id}/package', data={'package': 0}).status_code == 404, 'no requests for hidden coaches')
    home = guest.get('/').get_data(as_text=True)
    check(f'/coaches/{k.id}' in home and f'/coaches/{soon.id}' in home and f'/coaches/{hidden.id}"' not in home,
          'the home page shows cards for the coaches on the website')

    for lang in ('ar', 'ku'):
        guest.get(f'/set-language/{lang}')
        check(guest.get(f'/coaches/{k.id}').status_code == 200, f'the profile renders in {lang}')
    guest.get('/set-language/en')

    Settings.query.first().module_training = False
    db.session.commit()
    check(guest.get(f'/coaches/{k.id}').status_code == 404, 'with Training switched off there is no profile page')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
