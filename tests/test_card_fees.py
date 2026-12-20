"""Membership card fees count as revenue: the card price beyond the credit it loads.

    py tests/test_card_fees.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'card_fees.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User, Settings  # noqa: E402
from app.models.membership import MembershipPlan, CardTransaction  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import monthly_report, owner_live  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


with app.app_context():
    admin = User.query.filter_by(role='super_admin').first()
    s = Settings.query.first()
    # Put every card movement one hour into today's venue day, so each view sees it.
    day = owner_live.venue_day(owner_live.datetime.now(), s)
    _hours, start, _end = owner_live._window(day, s)
    when = start + timedelta(hours=1)
    the_day = when.date()

    def at_when(member):
        for tx in CardTransaction.query.filter_by(member_id=member.id).all():
            tx.created_at = when
        db.session.commit()

    before = monthly_report._money_totals(the_day, the_day, when.replace(hour=0, minute=0), when.replace(hour=23, minute=59))[0]
    base_cards = before['cards']

    paid = MembershipPlan(name='Fee test Gold', price=25000, included_credit=10000, validity_days=365, min_deposit=10 ** 9)
    free = MembershipPlan(name='Fee test Free', price=0, included_credit=0, validity_days=365, min_deposit=10 ** 9)
    generous = MembershipPlan(name='Fee test Promo', price=20000, included_credit=30000, validity_days=365, min_deposit=10 ** 9)
    db.session.add_all([paid, free, generous])
    db.session.commit()

    # 25,000 card with 10,000 credit inside -> 15,000 fee; a 50,000 top-up is not revenue yet
    m1 = ms.sell_card('Fee One', '07501110001', plan=paid, paid_method='cash', topup=50000, topup_method='card')
    sale = CardTransaction.query.filter_by(member_id=m1.id, kind='purchase').first()
    topup = CardTransaction.query.filter_by(member_id=m1.id, kind='topup').first()
    check(ms.card_fee(sale) == 15000, 'card sale: fee is price minus included credit (25,000 - 10,000)')
    check(ms.card_fee(topup) == 0, 'top-up is not a card fee')
    ms.renew(m1, method='cash')
    renewal = CardTransaction.query.filter_by(member_id=m1.id, kind='renewal').first()
    check(ms.card_fee(renewal) == 15000, 'renewal: fee is price minus included credit')

    m2 = ms.sell_card('Fee Two', '07501110002', plan=free)
    check(ms.card_fee(CardTransaction.query.filter_by(member_id=m2.id, kind='purchase').first()) == 0, 'free card: no fee')
    m3 = ms.sell_card('Fee Three', '07501110003', plan=generous)
    check(ms.card_fee(CardTransaction.query.filter_by(member_id=m3.id, kind='purchase').first()) == 0,
          'card loading more credit than its price: no fee (never negative)')
    for m in (m1, m2, m3):
        at_when(m)

    rows = ms.card_fee_rows(when - timedelta(minutes=1), when + timedelta(minutes=1))
    check(sorted(int(f) for _t, f in rows if _t.member_id in (m1.id, m2.id, m3.id)) == [15000, 15000],
          'card_fee_rows lists only the sale and renewal with a fee')

    # Monthly report (and the owner dashboard week, which uses the same totals)
    data = monthly_report.collect(the_day.year, the_day.month)
    check(data['sources']['cards'] - base_cards == 30000, 'monthly report: 30,000 under Membership card fees')
    check(data['revenue'] == sum(data['sources'].values()), 'monthly report: card fees are part of total revenue')
    pdf = monthly_report.build_pdf(data)
    check(bool(pdf), 'monthly report PDF builds')

    # Owner dashboard, today
    snap = owner_live.snapshot(now=when + timedelta(minutes=5))
    check(snap['today']['sources']['cards'] >= 30000, 'owner dashboard: card fees in today\'s sources')
    check(any(r['source'] == 'cards' for r in snap['feed']), 'owner dashboard: card fee in the money feed')

    # Reports page
    c = app.test_client()
    with c.session_transaction() as tx:
        tx['_user_id'] = str(admin.id)
    r = c.get(f'/admin/reports?from={the_day}&to={the_day}')
    body = r.get_data(as_text=True)
    check(r.status_code == 200 and 'Membership card fees' in body, 'reports page shows Membership card fees')
    check('30,000' in body, 'reports page shows the 30,000 fee total')
    r = c.get(f'/admin/reports/monthly.pdf?month={the_day:%Y-%m}')
    check(r.status_code == 200, 'monthly PDF download works')
    r = c.get('/admin/owner')
    check(r.status_code == 200, 'owner dashboard page renders')

shutil.rmtree(tmp, ignore_errors=True)
print(f'\n{len(failures)} failure(s)')
sys.exit(1 if failures else 0)
