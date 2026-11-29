"""Smoke test: every admin/POS GET page renders for a super admin (and staff limits hold).

    py tests/smoke_admin.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
src_db = os.path.join(ROOT, 'instance', 'alpago.db')
db_copy = os.path.join(tmp, 'smoke.db')
shutil.copy(src_db, db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User, Booking, POSSession, Settings  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True, PROPAGATE_EXCEPTIONS=False)

failures = []


def check(client, url, expect=(200,), label=''):
    r = client.get(url)
    ok = r.status_code in expect
    if not ok:
        body = r.get_data(as_text=True)
        snippet = body[:300]
        if r.status_code == 500:  # replay with exceptions propagating to capture the traceback
            import traceback
            app.config['PROPAGATE_EXCEPTIONS'] = True
            try:
                client.get(url)
            except Exception:
                snippet = traceback.format_exc()[-1800:]
            app.config['PROPAGATE_EXCEPTIONS'] = False
        failures.append(f'{label}{url} -> {r.status_code}\n{snippet}')
    print(('ok  ' if ok else 'FAIL'), r.status_code, label + url)
    return r


with app.app_context():
    s = Settings.query.first()
    s.module_store = s.module_gaming = s.module_training = True  # exercise every module page
    admin = User.query.filter_by(role='super_admin').first()
    staff = User.query.filter_by(username='smoke_staff').first()
    if not staff:
        staff = User(username='smoke_staff', email='smoke_staff@alpago.local', role='staff')
        staff.can_use_pos = True
        staff.can_manage_bookings = False
        staff.can_access_dashboard = False
        staff.set_password('x' * 12)
        db.session.add(staff)
    # one closed POS session so receipt/invoice pages have data
    sess = POSSession.query.first()
    if not sess:
        from datetime import datetime, timedelta
        sess = POSSession(session_type='stadium', stadium_id=1, start_time=datetime.now() - timedelta(minutes=70),
                          end_time=datetime.now(), status='paid', payment_method='cash',
                          play_time_minutes=70, play_time_price=80000, total_amount=80000)
        db.session.add(sess)
    # a pending booking so detail pages and the status flow have data (fresh CI database)
    if not Booking.query.filter_by(status='pending').first():
        from datetime import date, time
        db.session.add(Booking(stadium_id=1, customer_name='Smoke Guest', customer_phone='07501234567',
                               date=date.today(), start_time=time(18), end_time=time(19), duration_hours=1,
                               original_price=40000, final_price=40000, status='pending'))
    db.session.commit()
    admin_id, staff_id, sess_id = admin.id, staff.id, sess.id
    booking_id = Booking.query.first().id

    skip_prefix = ('/static', '/tapane', '/booking/', '/store/')
    pages = []
    for rule in app.url_map.iter_rules():
        if 'GET' not in rule.methods or rule.arguments:
            continue
        if not rule.rule.startswith(('/admin', '/pos', '/auth')):
            continue
        if any(x in rule.rule for x in ('/api/', 'tapane', 'logout', 'export', 'vapid', 'push/', 'live-data', 'barcode-image')):
            continue
        pages.append(rule.rule)
    pages += [f'/admin/booking/{booking_id}', f'/pos/receipt/{sess_id}', f'/admin/invoices/{sess_id}',
              f'/pos/session/{sess_id}', '/admin/bookings?date=2026-11-29', '/admin/api/timeline',
              '/admin/api/live-dashboard', '/admin/dashboard/live-data', '/', '/sw.js', '/robots.txt', '/nope-404']

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    for url in sorted(set(pages)):
        check(c, url, expect=(200, 302) if url != '/nope-404' else (404,), label='[admin] ')

# Same pages in Arabic and Kurdish (exercises the L()/t() translation paths and RTL templates)
for lang in ('ar', 'ku'):
    with app.test_client() as c:
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
            sess_tx['lang'] = lang
        for url in sorted(set(pages)):
            if url.startswith(('/admin', '/pos')):
                check(c, url, expect=(200, 302), label=f'[admin-{lang}] ')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(staff_id)
        sess_tx['_fresh'] = True
    check(c, '/pos/', label='[staff] ')
    for url in ('/admin/dashboard', '/admin/users', '/admin/settings', '/admin/reports', '/admin/pending-bookings'):
        r = check(c, url, expect=(302,), label='[staff-denied] ')
    r = c.get('/admin/api/user/1/toggle')
    print('ok  ' if r.status_code in (403, 405) else 'FAIL', r.status_code, '[staff] api blocked')

# POST flows changed during the Alpago restyle
def expect(cond, label):
    print('ok  ' if cond else 'FAIL', label)
    if not cond:
        failures.append(label)


with app.app_context():
    from app.models.expense import Expense
    from app.models.manual_debt import ManualDebt
    exp = Expense(category='other', amount=5000, description='smoke')
    debt = ManualDebt(name='Smoke', amount=10000)
    pend = Booking.query.filter_by(status='pending').first()
    db.session.add_all([exp, debt]); db.session.commit()
    exp_id, debt_id, pend_id = exp.id, debt.id, (pend.id if pend else None)

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    expect(c.get(f'/admin/expenses/{exp_id}/delete').status_code == 405, '[post] expense delete refuses GET')
    r = c.post(f'/admin/expenses/{exp_id}/delete')
    with app.app_context():
        expect(r.status_code == 302 and db.session.get(Expense, exp_id) is None, '[post] expense delete via POST')
    r = c.post(f'/admin/manual-debts/{debt_id}/mark-paid')
    with app.app_context():
        expect(r.status_code == 302 and db.session.get(ManualDebt, debt_id).status == 'paid', '[post] debt mark-paid via POST')
    if pend_id:
        r = c.post(f'/admin/api/booking/{pend_id}/status', json={'status': 'confirmed'})
        d = r.get_json() or {}
        expect(d.get('success') and 'whatsapp_url' in d and 'customer_pushed' in d,
               '[post] status change returns customer notify info')
        expect(d.get('message', '').startswith('Booking ALP-'), '[post] status message is English with booking code')

with app.test_client() as c:
    check(c, '/admin/dashboard', expect=(302,), label='[anon] ')
    check(c, '/pos/', expect=(302,), label='[anon] ')
    check(c, '/auth/login', label='[anon] ')

shutil.rmtree(tmp, ignore_errors=True)
print('\n%d failure(s)' % len(failures))
for f in failures:
    print('-' * 70)
    print(f)
sys.exit(1 if failures else 0)
