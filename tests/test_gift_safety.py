"""Gift money safety: a paid bill cannot be deleted, value without a bill is for managers with a
reason, and a manager can give back what is left on a partly used gift.

    py tests/test_gift_safety.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'gift_safety.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User, POSSession  # noqa: E402
from app.models.gift_card import GiftCard, GiftUse  # noqa: E402
from app.models.pos_order import POSOrder, POSOrderItem  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.models.table import Table  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import site_content  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def gift(amount, method='cash', expired=False):
    g = gs.sell_at_counter(amount, 'ivory', 'Sara', 'Ali', None, '', method)
    if expired:
        g.expires_on = date.today() - timedelta(days=1)
        db.session.commit()
    return g


def bill(qty):
    s = POSSession(session_type='table', table_id=table_id, status='active', start_time=datetime.now())
    db.session.add(s)
    db.session.flush()
    o = POSOrder(session_id=s.id, status='pending')
    db.session.add(o)
    db.session.flush()
    db.session.add(POSOrderItem(order_id=o.id, product_id=product_id, quantity=qty, price=10000))
    db.session.flush()
    o.calculate_total()
    db.session.commit()
    return s.id


def fresh(model, pk):
    db.session.expire_all()
    return db.session.get(model, pk)


class As:
    """A logged-in test client. The clients share this app context, so drop the cached user first."""

    def __init__(self, user_id):
        self.client = app.test_client()
        with self.client.session_transaction() as tx:
            tx['_user_id'] = str(user_id)
            tx['_fresh'] = True

    def _fresh(self):
        g.pop('_login_user', None)
        site_content.forget()

    def get(self, *a, **kw):
        self._fresh()
        return self.client.get(*a, **kw)

    def post(self, *a, **kw):
        self._fresh()
        return self.client.post(*a, **kw)


with app.app_context():
    db.session.merge(SiteOption(key='x_gifts_on', value='1'))
    admin = User.query.filter_by(role='super_admin').first()
    staff = User(username='gift_safety_staff', email='gift_safety_staff@example.test', role='staff', can_use_pos=True)
    staff.set_password('x' * 12)
    staff.sync_role_flags()
    t = Table.query.first() or Table(name='Gift safety table', capacity=4, is_active=True)
    p = Product(name_en='Gift safety drink', name_ar='مشروب', name_ku='خوارن', price=10000, stock=500,
                is_active=True, show_in_pos=True)
    db.session.add_all([staff, t, p])
    db.session.commit()
    site_content.forget()
    table_id, product_id, admin_id, staff_id = t.id, p.id, admin.id, staff.id
    boss, clerk = As(admin_id), As(staff_id)
    today = date.today()
    start, end = datetime.combine(today, datetime.min.time()), datetime.combine(today, datetime.max.time())

    # ---- 1. a paid bill cannot be deleted ----
    g1 = gift(50000)
    sid = bill(3)
    clerk.post(f'/pos/session/{sid}/close', data={'manual_discount': '0', 'payment_method': 'gift', 'gift_code': g1.code})
    check(fresh(POSSession, sid).status != 'active' and fresh(GiftCard, g1.id).balance == 20000, 'bill paid by gift')
    r = clerk.post(f'/pos/session/{sid}/cancel')
    check(fresh(POSSession, sid) is not None, 'a bill paid by gift is not deleted')
    check(fresh(GiftCard, g1.id).balance == 20000 and GiftUse.query.filter_by(pos_session_id=sid).count() == 1,
          'the gift payment stays linked to the bill')
    check(r.status_code == 302 and r.headers['Location'].endswith('/pos/archive'), 'staff go to the receipts, which they can open')
    check('cannot be cancelled' in clerk.get(r.headers['Location']).get_data(as_text=True), 'staff are told why')
    r = boss.post(f'/pos/session/{sid}/cancel')
    check(f'/invoices/{sid}' in r.headers['Location'] and fresh(POSSession, sid) is not None,
          'a manager is refused too, and sent to the invoice to make a return')

    sid2 = bill(1)
    clerk.post(f'/pos/session/{sid2}/close', data={'manual_discount': '0', 'payment_method': 'cash'})
    clerk.post(f'/pos/session/{sid2}/cancel')
    check(fresh(POSSession, sid2) is not None, 'a bill paid in cash is not deleted either')

    sid3 = bill(2)
    r = clerk.post(f'/pos/session/{sid3}/cancel')
    check(fresh(POSSession, sid3) is None and r.headers['Location'].rstrip('/').endswith('/pos'),
          'an open, unpaid bill can still be cancelled')

    # ---- 2. value without a bill: managers only, with a reason ----
    g2 = gift(40000)
    body = clerk.get('/admin/gifts').get_data(as_text=True)
    check(f'/admin/gifts/{g2.id}/use' not in body and 'POS &gt; Gift card' in body,
          'staff see no counter use form, just where to spend it')
    clerk.post(f'/admin/gifts/{g2.id}/use', data={'amount': '10000', 'note': 'Court hour'})
    check(fresh(GiftCard, g2.id).balance == 40000, 'staff cannot take value without a bill')
    check(f'/admin/gifts/{g2.id}/use' in boss.get('/admin/gifts').get_data(as_text=True), 'managers see the form')
    boss.post(f'/admin/gifts/{g2.id}/use', data={'amount': '10000', 'note': ''})
    check(fresh(GiftCard, g2.id).balance == 40000, 'a manager must give a reason')
    boss.post(f'/admin/gifts/{g2.id}/use', data={'amount': '10000', 'note': 'Old voucher'})
    g2 = fresh(GiftCard, g2.id)
    check(g2.balance == 30000 and g2.uses[-1].note == 'Old voucher', 'a manager can, with a reason')
    use_id = g2.uses[-1].id
    clerk.post(f'/admin/gifts/uses/{use_id}/undo')
    check(fresh(GiftCard, g2.id).balance == 30000, 'staff cannot give a counter use back')
    boss.post(f'/admin/gifts/uses/{use_id}/undo')
    check(fresh(GiftCard, g2.id).balance == 40000, 'a manager can')

    # ---- 3. give back what is left ----
    base = gs.money_report(start, end)
    g3 = gift(60000, 'card')
    gs.use(g3, 25000, note='Court')
    clerk.post(f'/admin/gifts/{g3.id}/cancel', data={'reason': 'Moving away'})
    check(fresh(GiftCard, g3.id).status == 'active', 'staff cannot give money back')
    boss.post(f'/admin/gifts/{g3.id}/cancel', data={'reason': ''})
    check(fresh(GiftCard, g3.id).status == 'active', 'giving money back needs a reason')
    body = boss.get('/admin/gifts').get_data(as_text=True)
    check('Refund the rest' in body and '35,000' in body, 'managers see Refund the rest on a partly used gift')
    r = boss.post(f'/admin/gifts/{g3.id}/cancel', data={'reason': 'Moving away'})
    g3 = fresh(GiftCard, g3.id)
    check(g3.status == 'cancelled' and g3.balance == 0 and g3.cancelled_at, 'a partly used gift is closed')
    refund = [u for u in g3.uses if u.kind == 'refund']
    check(len(refund) == 1 and refund[0].amount == 35000 and 'Moving away' in refund[0].note
          and refund[0].user_id == admin_id, 'the refund is in its history, with who and why')
    check('35,000 IQD back' in boss.get(r.headers['Location']).get_data(as_text=True), 'manager told how much to give back')
    rep = gs.money_report(start, end)
    check(rep['refunded'] - base['refunded'] == 35000 and rep['refunded_card'] - base['refunded_card'] == 35000,
          'report counts 35,000 given back, not the full 60,000')
    check(rep['refunded_count'] - base['refunded_count'] == 1, 'report counts one refund')
    check(rep['used_counter'] - base['used_counter'] == 25000, 'the part used still counts as used')
    check(gs.open_value() == sum(float(x.balance) for x in GiftCard.query.filter_by(status='active').all()
                                 if not x.is_expired(today)), 'nothing left open on the refunded gift')
    check(refund[0].method == 'card', 'by default it goes back the way it was paid (card)')

    # the manager chooses cash for a gift paid by card
    base2 = gs.money_report(start, end)
    g8 = gift(50000, 'card')
    gs.use(g8, 10000, note='Court')
    body = boss.get('/admin/gifts').get_data(as_text=True)
    check('name="method"' in body and '<option value="card" selected>' in body, 'refund form offers cash or card, set to how it was paid')
    r = boss.post(f'/admin/gifts/{g8.id}/cancel', data={'reason': 'No card machine', 'method': 'cash'})
    row = [u for u in fresh(GiftCard, g8.id).uses if u.kind == 'refund'][0]
    check(row.method == 'cash' and row.amount == 40000, 'the manager can give it back in cash instead')
    check('40,000 IQD back in cash' in boss.get(r.headers['Location']).get_data(as_text=True), 'manager told to give cash')
    rep2 = gs.money_report(start, end)
    check(rep2['refunded_cash'] - base2['refunded_cash'] == 40000 and rep2['refunded_card'] == base2['refunded_card'],
          'report counts it as cash given back, not card')
    g9 = gift(20000)
    boss.post(f'/admin/gifts/{g9.id}/cancel', data={'reason': 'Odd method', 'method': 'gift'})
    check(fresh(GiftCard, g9.id).status == 'active', 'only cash or card')

    boss.post(f'/admin/gifts/{g3.id}/cancel', data={'reason': 'Again'})
    check(len([u for u in fresh(GiftCard, g3.id).uses if u.kind == 'refund']) == 1, 'cannot be refunded twice')

    g4 = gift(30000, expired=True)
    boss.post(f'/admin/gifts/{g4.id}/cancel', data={'reason': 'Late'})
    check(fresh(GiftCard, g4.id).status == 'active', 'an expired gift gives nothing back')
    g5 = gift(20000)
    gs.use(g5, 20000, note='All of it')
    boss.post(f'/admin/gifts/{g5.id}/cancel', data={'reason': 'Nothing'})
    check(fresh(GiftCard, g5.id).status == 'used', 'a used-up gift gives nothing back')

    # a refunded gift can take no value back from a return
    sid4 = bill(1)
    g6 = gift(30000)
    clerk.post(f'/pos/session/{sid4}/close', data={'manual_discount': '0', 'payment_method': 'gift', 'gift_code': g6.code})
    boss.post(f'/admin/gifts/{g6.id}/cancel', data={'reason': 'Refunded'})
    try:
        gs.settle_pos_return(fresh(POSSession, sid4), 10000, 'Return')
        check(False, 'a return cannot put value on a refunded gift')
    except gs.GiftError:
        db.session.rollback()
        check(True, 'a return cannot put value on a refunded gift')

    # unpaid gifts: anyone with the POS can drop them, no money involved
    g7 = gs.ask(40000, 'ivory', 'Sara', 'Ali', None, '0750' + str(datetime.now().microsecond).zfill(7))
    clerk.post(f'/admin/gifts/{g7.id}/cancel')
    g7 = fresh(GiftCard, g7.id)
    check(g7.status == 'cancelled' and not [u for u in g7.uses if u.kind == 'refund'], 'staff can drop an unpaid gift')

print()
print('FAILURES:', len(failures))
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
