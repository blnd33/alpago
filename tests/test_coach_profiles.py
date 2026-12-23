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
