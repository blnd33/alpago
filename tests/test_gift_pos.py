"""Gift cards as a POS payment: full and partial payment, split bills, quick sale, returns.

    py tests/test_gift_pos.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'gift_pos.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User, POSSession  # noqa: E402
from app.models.gift_card import GiftCard, GiftUse  # noqa: E402
from app.models.membership import Member  # noqa: E402
from app.models.pos_order import POSOrder, POSOrderItem  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.models.table import Table  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import site_content  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def gift(amount, expired=False, paid=True):
    g = gs.ask(amount, 'ivory', 'Sara', 'Ali', 'Enjoy', '0750' + str(datetime.now().microsecond).zfill(7))
    if paid:
        gs.mark_paid(g, 'cash')
    if expired:
        g.expires_on = date.today() - timedelta(days=1)
        db.session.commit()
    return g


def bill(qty, member=None):
    s = POSSession(session_type='table', table_id=table_id, status='active', start_time=datetime.now(),
                   member_id=member.id if member else None)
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


def close(client, sid, **form):
    form.setdefault('manual_discount', '0')
    return client.post(f'/pos/session/{sid}/close', data=form)


def fresh(model, pk):
    db.session.expire_all()
    return db.session.get(model, pk)


with app.app_context():
    admin = User.query.filter_by(role='super_admin').first()
    t = Table.query.first() or Table(name='Gift test table', capacity=4, is_active=True)
    p = Product(name_en='Gift test drink', name_ar='مشروب', name_ku='خوارن', price=10000, stock=500,
                is_active=True, show_in_pos=True)
    db.session.add_all([t, p])
    db.session.commit()
    table_id, product_id = t.id, p.id

    c = app.test_client()
    with c.session_transaction() as tx:
        tx['_user_id'] = str(admin.id)

    # ---- looking up a code at the till ----
    g1 = gift(50000)
    r = c.post('/pos/gift/lookup', json={'code': g1.code.lower().replace('-', ' ')})
    check(r.get_json()['success'] and r.get_json()['gift']['balance'] == 50000, 'lookup finds a paid gift, any case or spacing')
    for label, g in (('unpaid', gift(20000, paid=False)), ('expired', gift(20000, expired=True))):
        r = c.post('/pos/gift/lookup', json={'code': g.code}).get_json()
        check(not r['success'] and r['message'], f'lookup refuses an {label} gift: {r["message"]}')
    r = c.post('/pos/gift/lookup', json={'code': 'GIFT-ZZZZ-ZZZZ'}).get_json()
    check(not r['success'], 'lookup refuses an unknown code')

    # ---- the gift covers the whole bill ----
    sid = bill(3)
    close(c, sid, payment_method='gift', gift_code=g1.code)
    s, g = fresh(POSSession, sid), fresh(GiftCard, g1.id)
    check(s.status == 'paid' and s.payment_method == 'gift', 'bill paid fully by gift is a gift bill')
    check(int(g.balance) == 20000, 'gift balance drops by the bill (50,000 -> 20,000)')
    check(s.payment_breakdown() == {'gift': 30000}, 'reports count the bill under gift, not cash')
    use = GiftUse.query.filter_by(gift_id=g1.id, kind='pos').first()
    check(use is not None and use.pos_session_id == sid, 'the gift use is linked to the bill')
    full_bill = sid

    # ---- the gift covers part, the rest in cash ----
    sid = bill(4)
    close(c, sid, payment_method='gift', gift_code=g1.code, gift_rest_method='cash')
    s, g = fresh(POSSession, sid), fresh(GiftCard, g1.id)
    parts = sorted((pp.method, int(pp.amount)) for pp in s.payment_parts())
    check(s.status == 'paid' and s.payment_method == 'split', 'partly gift-paid bill is stored as a split')
    check(parts == [('cash', 20000), ('gift', 20000)], f'gift 20,000 + cash 20,000 (got {parts})')
    check(int(g.balance) == 0 and g.status == 'used', 'gift is used up')
    partial_bill = sid

    # ---- not enough on the gift and no method for the rest: nothing happens ----
    g2 = gift(15000)
    sid = bill(4)
    close(c, sid, payment_method='gift', gift_code=g2.code)
    check(fresh(POSSession, sid).status == 'active' and int(fresh(GiftCard, g2.id).balance) == 15000,
          'partial gift without a method for the rest leaves the bill open and the gift untouched')
    r = close(c, sid, payment_method='gift', gift_code=gift(20000, expired=True).code, gift_rest_method='cash')
    check(fresh(POSSession, sid).status == 'active', 'an expired gift cannot pay')

    # ---- the rest from membership card credit ----
    member = ms.sell_card('Gift Member', '07509991111', topup=100000)
    sid = bill(4, member=member)
    before = fresh(Member, member.id).balance
    close(c, sid, payment_method='gift', gift_code=g2.code, gift_rest_method='credit')
    s = fresh(POSSession, sid)
    total = int(round(s.total_amount))
    check(s.status == 'paid' and int(fresh(GiftCard, g2.id).balance) == 0, 'gift + card credit: gift used up')
    check(int(round(before - fresh(Member, member.id).balance)) == total - 15000,
          f'gift + card credit: credit pays the other {total - 15000:,} IQD')

    # ---- split bill, one player pays with a gift ----
    g3 = gift(20000)
    sid = bill(3)
    close(c, sid, payment_method='split', split_payer=['A', 'B'], split_amount=['20000', '10000'],
          split_method=['gift', 'cash'], split_gift_code=[g3.code, ''])
    s = fresh(POSSession, sid)
    check(s.status == 'paid' and s.payment_breakdown() == {'gift': 20000, 'cash': 10000}, 'split: gift part + cash part')
    check(int(fresh(GiftCard, g3.id).balance) == 0, 'split: gift part taken from the gift')
    sid = bill(3)
    g4 = gift(10000)
    close(c, sid, payment_method='split', split_payer=['A', 'B'], split_amount=['20000', '10000'],
          split_method=['gift', 'cash'], split_gift_code=[g4.code, ''])
    check(fresh(POSSession, sid).status == 'active' and int(fresh(GiftCard, g4.id).balance) == 10000,
          'split: a gift part bigger than the gift is refused')
    close(c, sid, payment_method='split', split_payer=['A', 'B'], split_amount=['20000', '10000'],
          split_method=['gift', 'cash'], split_gift_code=['', ''])
    check(fresh(POSSession, sid).status == 'active', 'split: a gift part without a code is refused')

    # ---- quick sale ----
    g5 = gift(100000)
    r = c.post('/pos/quick-sale/checkout', json={'items': [{'product_id': product_id, 'quantity': 2}],
                                                 'payment_method': 'gift', 'gift_code': g5.code}).get_json()
    check(r['success'] and fresh(POSSession, r['session_id']).payment_method == 'gift'
          and int(fresh(GiftCard, g5.id).balance) == 80000, 'quick sale paid by gift')
    g6 = gift(15000)
    r = c.post('/pos/quick-sale/checkout', json={'items': [{'product_id': product_id, 'quantity': 2}],
                                                 'payment_method': 'gift', 'gift_code': g6.code}).get_json()
    check(not r['success'], 'quick sale: partial gift without a method for the rest is refused')
    r = c.post('/pos/quick-sale/checkout', json={'items': [{'product_id': product_id, 'quantity': 2}],
                                                 'payment_method': 'gift', 'gift_code': g6.code,
                                                 'gift_rest_method': 'card'}).get_json()
    s = fresh(POSSession, r['session_id'])
    check(r['success'] and s.payment_breakdown() == {'gift': 15000, 'card': 5000}, 'quick sale: gift + card for the rest')

    # ---- returns go back on the gift, and undoing the return takes it off again ----
    item = fresh(POSSession, full_bill).orders[0].items[0]
    c.post(f'/admin/invoices/{full_bill}/return', data={f'qty_{item.id}': '1', 'mode': 'partial', 'refund_method': 'gift'})
    g = fresh(GiftCard, g1.id)
    check(int(g.balance) == 10000 and g.status == 'active', 'return on a gift bill puts 10,000 back on the gift')
    check(gs.pos_gift_paid(fresh(POSSession, full_bill)) == 20000, 'the bill now shows 20,000 paid by gift')
    ret = fresh(POSSession, full_bill).get_returns()[0]
    c.post(f'/admin/invoices/return/{ret.id}/undo')
    g = fresh(GiftCard, g1.id)
    check(int(g.balance) == 0 and g.status == 'used', 'undoing the return takes the 10,000 off the gift again')
    item = fresh(POSSession, partial_bill).orders[0].items[0]
    c.post(f'/admin/invoices/{partial_bill}/return', data={f'qty_{item.id}': '3', 'mode': 'partial', 'refund_method': 'gift'})
    check(not fresh(POSSession, partial_bill).get_returns() and int(fresh(GiftCard, g1.id).balance) == 0,
          'a refund bigger than the gift part of the bill is refused')

    # ---- pages show it ----
    for url in (f'/pos/receipt/{full_bill}', f'/pos/receipt/{partial_bill}', f'/admin/invoices/{partial_bill}',
                f'/pos/session/{bill(1)}', '/pos/quick-sale', '/admin/gifts', '/admin/reports',
                '/admin/invoices?payment=gift', '/pos/archive?payment=gift', '/admin/receipt-archive?payment=gift'):
        r = c.get(url)
        check(r.status_code == 200, f'{url} renders')
    body = c.get(f'/pos/receipt/{partial_bill}').get_data(as_text=True)
    check(g1.number in body and 'Paid by gift card' in body, 'receipt shows which gift paid and how much')
    body = c.get('/admin/invoices?payment=gift').get_data(as_text=True)
    check(f'#{partial_bill}' in body or f'/invoices/{partial_bill}' in body, 'the Gift card filter finds split bills with a gift part')

    # ---- switched off ----
    db.session.merge(SiteOption(key='x_gifts_on', value='0'))
    db.session.commit()
    site_content.forget()   # the test client shares this app context, so drop its cached options
    check(c.post('/pos/gift/lookup', json={'code': g5.code}).status_code == 404, 'lookup is off when gift cards are off')
    sid = bill(1)
    close(c, sid, payment_method='gift', gift_code=g5.code)
    check(fresh(POSSession, sid).status == 'active', 'no gift payment when gift cards are off')
    check('data-method="gift"' not in c.get(f'/pos/session/{sid}').get_data(as_text=True), 'no gift button when off')

shutil.rmtree(tmp, ignore_errors=True)
print(f'\n{len(failures)} failure(s)')
sys.exit(1 if failures else 0)
