"""Gift card money in the reports: sold, given back on cancel, used, expired, and still held.

    py tests/test_gift_money.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'gift_money.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import monthly_report  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def gift(amount, method='cash', phone='0750'):
    g = gs.ask(amount, 'ivory', 'Sara', 'Ali', None, phone + str(datetime.now().microsecond).zfill(7))
    if method:
        gs.mark_paid(g, method)
    return g


with app.app_context():
    admin = User.query.filter_by(role='super_admin').first()
    today = date.today()
    start, end = datetime.combine(today, datetime.min.time()), datetime.combine(today, datetime.max.time())
    base = gs.money_report(start, end)
    base_open = gs.open_value()

    a = gift(40000, 'cash')
    b = gift(60000, 'card')
    c = gift(20000, 'cash')
    gift(30000, None)                           # unpaid: no money yet
    check(gs.cancel(c, 'Changed mind') == 20000 and c.cancelled_at is not None, 'cancelling a paid gift records when')
    gs.use(a, 10000, note='Coffee')             # counter use
    member = ms.sell_card('Gift Money Member', '07502220001')
    gs.to_card(b, member)                       # 60,000 moved onto a member card

    rep = gs.money_report(start, end)

    def delta(k):
        return rep[k] - base[k]
    check(delta('sold') == 3 and delta('money_in') == 120000, 'three paid gifts, 120,000 received (unpaid one left out)')
    check(delta('cash') == 60000 and delta('card') == 60000, 'split by how they were paid')
    check(delta('refunded') == 20000 and delta('refunded_count') == 1, 'the cancelled gift gives 20,000 back')
    check(delta('net_in') == 100000 and delta('net_cash') == 40000 and delta('net_card') == 60000,
          'net money in: 100,000 (cash 40,000, card 60,000)')
    check(delta('used_counter') == 10000 and delta('to_cards') == 60000, 'counter use and moves onto cards are counted')
    check(gs.open_value() - base_open == 30000, 'still held on gifts: 30,000 (a has 30,000 left; b is on a card)')

    yesterday = today - timedelta(days=1)
    if yesterday.month == today.month:
        e = gift(15000, 'cash')
        e.expires_on = yesterday
        db.session.commit()
        check(gs.money_report(start.replace(day=1), end)['expired_unused'] >= 15000, 'expired unused value is reported')
        check(gs.open_value() - base_open == 30000, 'an expired gift is not counted as held')

    data = monthly_report.collect(today.year, today.month)
    check(data['gifts']['net_in'] >= 100000, 'monthly report has the gift money')
    check(data['held']['gifts'] == gs.open_value() and data['held']['cards'] == data['members']['outstanding'],
          'monthly report: money held for guests = card credit + gift value')
    check(bool(monthly_report.build_pdf(data)), 'monthly report PDF builds with the gift section')

    client = app.test_client()
    with client.session_transaction() as tx:
        tx['_user_id'] = str(admin.id)
    r = client.get(f'/admin/reports?from={today}&to={today}')
    body = r.get_data(as_text=True)
    check(r.status_code == 200 and 'Gift cards sold' in body, 'Reports page shows gift cards sold')
    check('Given back on cancelled gifts' in body and '-20,000' in body, 'Reports page shows the money given back')
    check(client.get(f'/admin/reports/monthly.pdf?month={today:%Y-%m}').status_code == 200, 'monthly PDF downloads')
    check(client.get('/admin/gifts').status_code == 200, 'Admin > Gift cards still renders')

shutil.rmtree(tmp, ignore_errors=True)
print(f'\n{len(failures)} failure(s)')
sys.exit(1 if failures else 0)
