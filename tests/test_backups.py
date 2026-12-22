"""Automatic backups: a checked, gzipped copy of the database every night, photo archives, pruning, the
emailed off-server copy, the super admin's Backups page, and the command deploy.sh runs before migrating.

    py tests/test_backups.py          (uses a throwaway copy of instance/alpago.db and a throwaway backup folder)
"""
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'backups.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'
os.environ['BACKUP_DIR'] = os.path.join(tmp, 'backups')
for k in ('SMTP_HOST', 'SMTP_USER', 'SMTP_PASSWORD', 'SMTP_FROM'):
    os.environ.pop(k, None)

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.booking import Booking  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.services import backup_service as bk  # noqa: E402
from app.services import push_service, site_content  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []
alerts = []
push_service.send_push_to_admins = lambda title, body, url='/': alerts.append((title, body, url))


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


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


def user(name, role, **flags):
    u = User(username=name, email=f'{name}@example.test', role=role, **flags)
    u.set_password('x' * 12)
    u.sync_role_flags()
    db.session.add(u)
    db.session.commit()
    return u.id


with app.app_context():
    boss = As(User.query.filter_by(role='super_admin').first().id)
    manager = As(user('backup_admin', 'admin', can_manage_settings=True, can_view_reports=True))
    bookings = Booking.query.count()

    print('\n== a copy of the database ==')
    e = bk.backup_database('manual')
    check(os.path.isfile(e['path']) and e['name'].endswith('-manual.db.gz'), 'a gzipped copy is made')
    check(bk.restore_check(e['path']) == bookings, 'it unpacks to a working database with every booking')
    with gzip.open(e['path']) as fh:
        check(fh.read(16) == b'SQLite format 3\x00', 'it is a SQLite file inside')
    check(not [n for n in os.listdir(bk.backup_dir()) if n.startswith('.tmp') or n.endswith('.part')], 'no temporary files left')

    print('\n== the nightly job ==')
    day = datetime(2030, 3, 4, 3, 30)
    check(bk.run_nightly(app, now=day) is None, 'not before 04:00')
    night = bk.run_nightly(app, now=day.replace(hour=4, minute=47))
    check(night and night['kind'] == 'daily', 'a nightly copy at 04:47')
    check(any(f['what'] == 'files' for f in bk.listing()), 'the first run also archives the photos')
    check(bk.run_nightly(app, now=day.replace(hour=5, minute=47)) is None, 'only once a day')
    n_files = len([f for f in bk.listing() if f['what'] == 'files'])
    bk.run_nightly(app, now=day + timedelta(days=1, hours=1))
    check(len([f for f in bk.listing() if f['what'] == 'files']) == n_files, 'photos are not archived again the next day')
    bk.run_nightly(app, now=day + timedelta(days=7, hours=1))
    check(len([f for f in bk.listing() if f['what'] == 'files']) == n_files + 1, 'photos again a week later')

    print('\n== old copies are pruned ==')
    for i in range(2, 70):
        bk.run_nightly(app, now=day + timedelta(days=i, hours=1))
    daily = [f for f in bk.listing() if f['what'] == 'db' and f['kind'] == 'daily']
    newest = daily[0]['when']
    recent = [f for f in daily if newest - f['when'] < timedelta(days=14)]
    check(len(recent) == 14, 'the last 14 nights are kept')
    months = sorted({f['when'].strftime('%Y-%m') for f in daily})
    check(len(daily) <= 14 + 6 and len(months) >= 3, 'older nights: one copy a month is kept')
    check(len([f for f in bk.listing() if f['what'] == 'files']) == 4, 'the last 4 photo archives are kept')
    for i in range(12):
        bk.run('manual', now=day + timedelta(days=80, minutes=i))
    check(len([f for f in bk.listing() if f['kind'] == 'manual']) == 10, 'the last 10 copies made by hand are kept')

    print('\n== email: the copy away from the server ==')
    sent = []
    bk.email_copy = lambda entry: sent.append(entry['name']) or ['owner@example.test']
    option('x_backup_email_days', 7)
    st = bk.status()
    check(not st['smtp'], 'without SMTP the page says email is not set up')
    from app.services import monthly_report
    monthly_report.smtp_config = lambda: {'host': 'smtp.example.test'}
    s = Settings.query.first()
    s.report_emails = 'owner@example.test'
    db.session.commit()
    option('bk_last_email', '')
    later = day + timedelta(days=100, hours=1)
    bk.run_nightly(app, now=later)
    check(len(sent) == 1 and bk._get('bk_last_email') == later.strftime('%Y-%m-%d %H:%M'), 'the nightly copy is emailed')
    bk.run_nightly(app, now=later + timedelta(days=1))
    check(len(sent) == 1, 'not again the next day')
    bk.run_nightly(app, now=later + timedelta(days=7))
    check(len(sent) == 2, 'again after 7 days')
    option('x_backup_email_days', 0)
    bk.run_nightly(app, now=later + timedelta(days=20))
    check(len(sent) == 2, '0 days: emailing is off')

    print('\n== a failed backup is reported ==')
    real = bk.backup_database
    bk.backup_database = lambda kind='manual', when=None: (_ for _ in ()).throw(bk.BackupError('disk full'))
    alerts.clear()
    bk.run_nightly(app, now=later + timedelta(days=30))
    check(bk._get('bk_last_error') == 'disk full' and any(t == 'Backup failed' for t, _b, _u in alerts), 'staff are alerted')
    bk.run_nightly(app, now=later + timedelta(days=30, hours=2))
    check(len([a for a in alerts if a[0] == 'Backup failed']) == 1, 'once a day, not every hour')
    page = boss.get('/admin/dashboard').get_data(as_text=True)
    check('disk full' in page and '/admin/backups' in page, 'the super admin sees it on the dashboard')
    bk.backup_database = real
    bk.run('manual')
    check(bk._get('bk_last_error') == '', 'a good backup clears the error')

    print('\n== the Backups page ==')
    r = boss.get('/admin/backups')
    html = r.get_data(as_text=True)
    check(r.status_code == 200 and 'Back up now' in html and 'How to restore a backup' in html, 'the super admin sees the page')
    check('gunzip -c' in html and 'systemctl stop alpago' in html, 'with the restore steps')
    r = manager.get('/admin/backups')
    check(r.status_code in (302, 403), 'an admin who is not the super admin is kept out')
    check('admin/backups' not in manager.get('/admin/dashboard').get_data(as_text=True), 'and does not see it in the menu')
    check(As().get('/admin/backups').status_code == 302, 'a visitor is sent to sign in')

    before = len(bk.listing())
    r = boss.post('/admin/backups/run')
    check(r.status_code == 302 and len(bk.listing()) >= before, '"Back up now" makes a copy')
    name = [f for f in bk.listing() if f['what'] == 'db'][0]['name']
    r = boss.get(f'/admin/backups/download/{name}')
    check(r.status_code == 200 and r.data[:2] == b'\x1f\x8b' and 'attachment' in r.headers.get('Content-Disposition', ''),
          'a copy can be downloaded')
    check(boss.get('/admin/backups/download/..%2F..%2Fbackups.db').status_code == 404, 'no other file can be downloaded')
    check(boss.get('/admin/backups/download/alpago-db-2000-01-01-0000-daily.db.gz').status_code == 404, 'an unknown name is 404')
    check(manager.get(f'/admin/backups/download/{name}').status_code in (302, 403), 'only the super admin downloads')

    for lang in ('en', 'ar', 'ku'):
        boss.get(f'/set-language/{lang}')
        check(boss.get('/admin/backups').status_code == 200, f'the page renders in {lang}')
    boss.get('/set-language/en')

    print('\n== the command deploy.sh runs ==')
    result = app.test_cli_runner().invoke(args=['backup', '--kind', 'deploy'])
    check(result.exit_code == 0 and 'Backup made' in result.output, 'flask backup --kind deploy works')
    check(any(f['kind'] == 'deploy' for f in bk.listing()), 'and leaves a "before an update" copy')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
