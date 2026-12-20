"""Gift card extras: extend a use-by date, a receipt for a gift sale, gift value on a member card as its
own kind, reminder days as a setting, and paying website bookings and store orders with a gift.

    py tests/test_gift_extras.py            (uses a throwaway copy of instance/alpago.db)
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
db_copy = os.path.join(tmp, 'gift_extras.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.booking import Booking  # noqa: E402
from app.models.category import Category  # noqa: E402
from app.models.gift_card import GiftCard, GiftUse  # noqa: E402
from app.models.membership import CardTransaction  # noqa: E402
from app.models.order import Order  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.services import card_auth  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import site_content, site_extras  # noqa: E402
from app.translations import get_translation  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def gift(amount, method='cash'):
    return gs.sell_at_counter(amount, 'ivory', 'Sara', 'Ali', None, '', method)


def fresh(model, pk):
    db.session.expire_all()
    return db.session.get(model, pk)


def option(key, value):
    db.session.merge(SiteOption(key=key, value=str(value)))
    db.session.commit()
    site_content.forget()


def unlock():
    """Each check starts with no wrong tries and no rate limit counted."""
    card_auth._CARD_FAILS.clear()
    rl._hits.clear()


class As:
    """A test client (logged in, or a guest). The clients share this app context, so drop the cached user first."""

    def __init__(self, user_id=None):
        self.client = app.test_client()
        if user_id:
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

    def delete(self, *a, **kw):
        self._fresh()
        return self.client.delete(*a, **kw)


with app.app_context():
    option('x_gifts_on', 1)
    option('x_preorder_on', 1)
    Settings.query.first().module_store = True
    admin = User.query.filter_by(role='super_admin').first()
    staff = User(username='gift_extras_staff', email='gift_extras_staff@example.test', role='staff', can_use_pos=True)
    staff.set_password('x' * 12)
    staff.sync_role_flags()
    cat = Category(name_ku='پێشوەخت', name_en='Pre-order drinks', is_active=True, preorder=True)
    db.session.add_all([staff, cat])
    db.session.flush()
    drink = Product(name_en='Extras juice', name_ar='عصير', name_ku='شەربەت', price=5000, stock=50, category_id=cat.id,
                    is_active=True, show_in_pos=True, show_in_website=True)
    db.session.add(drink)
    db.session.commit()
    admin_id, staff_id, drink_id = admin.id, staff.id, drink.id
    boss, clerk, guest = As(admin_id), As(staff_id), As()
    today = site_extras.now().date()

    # ---- 1. extend the use-by date ----
    g1 = gift(50000)
    old = g1.expires_on
    later = (old + timedelta(days=60)).isoformat()
    clerk.post(f'/admin/gifts/{g1.id}/extend', data={'until': later, 'reason': 'Was abroad'})
    check(fresh(GiftCard, g1.id).expires_on == old, 'staff cannot extend a gift')
    check(f'/admin/gifts/{g1.id}/extend' not in clerk.get('/admin/gifts').get_data(as_text=True), 'staff see no extend form')
    check(f'/admin/gifts/{g1.id}/extend' in boss.get('/admin/gifts').get_data(as_text=True), 'a manager sees the extend form')
    boss.post(f'/admin/gifts/{g1.id}/extend', data={'until': later, 'reason': ''})
    check(fresh(GiftCard, g1.id).expires_on == old, 'extending needs a reason')
    boss.post(f'/admin/gifts/{g1.id}/extend', data={'until': (old - timedelta(days=1)).isoformat(), 'reason': 'Too early'})
    check(fresh(GiftCard, g1.id).expires_on == old, 'the new date must be later than the old one')
    boss.post(f'/admin/gifts/{g1.id}/extend', data={'until': (today + timedelta(days=4 * 366)).isoformat(), 'reason': 'Too far'})
    check(fresh(GiftCard, g1.id).expires_on == old, 'at most three years ahead')
    g1 = fresh(GiftCard, g1.id)
    g1.reminder_stage = 2
    db.session.commit()
    boss.post(f'/admin/gifts/{g1.id}/extend', data={'until': later, 'reason': 'Was abroad'})
    g1 = fresh(GiftCard, g1.id)
    row = GiftUse.query.filter_by(gift_id=g1.id, kind='extend').first()
    check(g1.expires_on.isoformat() == later and g1.reminder_stage == 0, 'a manager extends it; reminders start again')
    check(row is not None and row.amount == 0 and 'Was abroad' in (row.note or '') and int(g1.balance) == 50000,
          'the extension is in the history, with no value taken')

    g2 = gift(30000)
    g2.expires_on = today - timedelta(days=3)
    db.session.commit()
    check(not g2.usable(today), 'an expired gift cannot be used')
    body = boss.get('/admin/gifts').get_data(as_text=True)
    check(f'/admin/gifts/{g2.id}/extend' in body, 'an expired gift with value left can be brought back')
    boss.post(f'/admin/gifts/{g2.id}/extend', data={'until': (today + timedelta(days=30)).isoformat(), 'reason': 'Goodwill'})
    check(fresh(GiftCard, g2.id).usable(today), 'brought back: the gift works again')

    g3 = gift(10000)
    gs.use(g3, 10000, note='All of it', kind='counter')
    try:
        gs.extend(fresh(GiftCard, g3.id), today + timedelta(days=500), 'No value')
        check(False, 'a used-up gift cannot be extended')
    except gs.GiftError:
        check(True, 'a used-up gift cannot be extended')

    # ---- 2. a receipt for a gift sale ----
    r = boss.get(f'/admin/gifts/{g1.id}/receipt')
    body = r.get_data(as_text=True)
    receipt = body[body.find('<article class="receipt"'):body.find('</article>')]
    check(r.status_code == 200 and g1.number in receipt and '50,000' in receipt, 'the receipt shows the gift and the amount')
    check(('····' + g1.code[-4:]) in receipt and g1.code not in receipt, 'the receipt shows only the end of the code')
    check(g1.expires_on.strftime('%Y-%m-%d') in receipt and 'Cash' in receipt, 'the receipt shows the use-by date and how it was paid')
    check('@page { size: 80mm auto' in body, 'the receipt prints on the 80mm till printer')
    check(f'/admin/gifts/{g1.id}/receipt' in boss.get('/admin/gifts').get_data(as_text=True), 'paid gifts have a Receipt link')
    unpaid = GiftCard(amount=40000, balance=0, style='ivory', to_name='A', from_name='B', buyer_phone='07501234500')
    db.session.add(unpaid)
    db.session.commit()
    r = boss.get(f'/admin/gifts/{unpaid.id}/receipt')
    check(r.status_code == 302, 'an unpaid gift has no receipt')
    r = clerk.post('/admin/gifts/sell', data={'amount': '40000', 'style': 'ivory', 'to_name': 'Lana', 'from_name': 'Rawa',
                                              'method': 'card', 'print': '1'})
    check(r.status_code == 302 and '/receipt' in r.headers['Location'] and 'autoprint=1' in r.headers['Location'],
          'selling with "print a receipt" opens the receipt and prints it')
    r = clerk.post('/admin/gifts/sell', data={'amount': '40000', 'style': 'ivory', 'to_name': 'Lana', 'from_name': 'Rawa',
                                              'method': 'card'})
    check(r.status_code == 302 and '/receipt' not in r.headers['Location'], 'without it, back to the gift list')
    check('autoprint' not in r.headers['Location'], 'no print without asking')

    # ---- 3. gift value on a member card has its own kind ----
    member = ms.sell_card('Gift Extras Member', '07502230001')
    g4 = gift(20000)
    gs.to_card(g4, member)
    tx = CardTransaction.query.filter_by(member_id=member.id, kind='gift').first()
    check(tx is not None and tx.credit_change == 20000 and not tx.money_in, 'gift to card is its own kind, with no new money')
    check(g4.number in (tx.note or '') and g4.code not in (tx.note or ''), 'the card history names the gift, not its code')
    check(CardTransaction.query.filter_by(member_id=member.id, kind='bonus').count() == 0, 'not recorded as a bonus')
    check(get_translation('tx_gift', 'en') == 'From a gift card', 'the card history has a name for it')

    # ---- 4. reminder days are a setting ----
    check(gs.remind_days() == (30, 7), 'reminders: 30 and 7 days by default')
    check('x_gift_remind_first' in site_extras.NUMBERS and 'x_gift_remind_last' in site_extras.NUMBERS,
          'both are on the Extras page')
    soon = gift(25000)
    soon.expires_on = today + timedelta(days=10)
    db.session.commit()
    option('x_gift_remind_first', 14)
    option('x_gift_remind_last', 0)
    due = dict((x.id, s) for x, s in gs.due_reminders(today))
    check(due.get(soon.id) == 1 and gs.remind_window() == 14, 'first reminder at 14 days, the last one switched off')
    option('x_gift_remind_last', 12)
    due = dict((x.id, s) for x, s in gs.due_reminders(today))
    check(due.get(soon.id) == 2, 'a last reminder at 12 days covers a gift with 10 days left')
    option('x_gift_remind_first', 0)
    option('x_gift_remind_last', 0)
    check(gs.due_reminders(today) == [], 'both at 0: no reminders')
    option('x_gift_remind_first', 30)
    option('x_gift_remind_last', 7)
    title = gs.push_text(soon, 'en', today)[0]
    check('10 days' in title, 'the push says how many days are left')

    # ---- 5. the intro text matches what the page does ----
    intro = get_translation('gift_intro', 'en')
    check('counter' in intro and 'online' in intro, 'the intro mentions counter sales and online spending')

    # ---- 6. pay a website booking with a gift ----
    day = (today + timedelta(days=6)).isoformat()

    def book(code, hour, items=None, ip='10.0.0.1'):
        unlock() if ip == '10.0.0.1' else None
        return guest.client.post('/booking/api/create-booking', environ_base={'REMOTE_ADDR': ip}, json={
            'stadium_id': 1, 'date': day, 'start_hour': hour, 'duration_hours': 1, 'customer_name': 'Online Guest',
            'customer_phone': '07501112233', 'payment': 'gift', 'gift_code': code, 'items': items or []})

    page = guest.get('/booking/').get_data(as_text=True)
    check('value="gift"' in page and 'bkGiftCode' in page, 'the booking page offers the gift card')
    option('x_gifts_on', 0)
    check('value="gift"' not in guest.get('/booking/').get_data(as_text=True), 'not when gift cards are off')
    r = book(g1.code, 18)
    check(r.status_code == 400 and Booking.query.filter_by(customer_phone='07501112233').count() == 0,
          'gift cards off: the gift cannot pay')
    option('x_gifts_on', 1)

    r = book('GIFT-NOPE-NOPE', 18)
    check(r.status_code == 400 and 'No gift card with that code' in r.get_json()['message'], 'a wrong code is refused')
    unlock()
    for _ in range(5):
        guest.client.post('/booking/api/create-booking', environ_base={'REMOTE_ADDR': '10.9.9.9'}, json={
            'stadium_id': 1, 'date': day, 'start_hour': 18, 'duration_hours': 1, 'customer_name': 'Guesser',
            'customer_phone': '07509999999', 'payment': 'gift', 'gift_code': 'GIFT-AAAA-AAAA'})
    rl._hits.clear()
    r = book(g1.code, 18, ip='10.9.9.9')
    check(r.status_code == 400 and 'Too many wrong codes' in r.get_json()['message'] and fresh(GiftCard, g1.id).balance == 50000,
          'after five wrong codes even a right one waits 15 minutes')
    r = book(unpaid.code, 18)
    check(r.status_code == 400 and 'not been paid' in r.get_json()['message'], 'an unpaid gift cannot pay')
    small = gift(20000)
    r = book(small.code, 18)
    check(r.status_code == 400 and 'Not enough on your gift card' in r.get_json()['message']
          and fresh(GiftCard, small.id).balance == 20000 and Booking.query.filter_by(customer_phone='07501112233').count() == 0,
          'a gift that does not cover the court: refused, nothing taken, no booking')

    r = book(g1.code, 18)
    data = r.get_json() or {}
    b = fresh(Booking, data.get('booking_id') or 0)
    g1 = fresh(GiftCard, g1.id)
    use = GiftUse.query.filter_by(gift_id=g1.id, kind='online').first()
    check(r.status_code == 201 and data.get('status') == 'confirmed' and b and b.status == 'confirmed',
          'paid by gift: the booking is confirmed at once')
    check(int(g1.balance) == 50000 - int(b.final_price) and use and use.booking_id == b.id,
          'the court price is taken from the gift and linked to the booking')
    check(g1.number in (b.notes or '') and g1.code not in (b.notes or ''), 'the booking notes name the gift, not its code')
    conf = guest.get(data['confirmation_url']).get_data(as_text=True)
    check(f'Paid with gift card {g1.number}' in conf, 'the confirmation page says it is paid by gift')
    check(f'/admin/bookings/' not in conf and b.booking_code in data['confirmation_url'], 'the confirmation link is the private one')

    r = boss.post(f'/admin/api/booking/{b.id}/status', json={'status': 'cancelled'})
    g1 = fresh(GiftCard, g1.id)
    back = GiftUse.query.filter_by(gift_id=g1.id, kind='online_back', booking_id=b.id).first()
    check(int(g1.balance) == 50000 and back is not None and back.amount == -int(b.final_price),
          'a cancelled booking puts the value back on the gift')
    check('given back' in (fresh(Booking, b.id).notes or ''), 'the booking notes say the value went back')
    boss.post(f'/admin/api/booking/{b.id}/status', json={'status': 'cancelled'})
    check(int(fresh(GiftCard, g1.id).balance) == 50000, 'cancelling twice does not give it back twice')

    # court and drinks, both from the gift
    g5 = gift(60000)
    r = book(g5.code, 19, items=[{'id': drink_id, 'qty': 2}])
    data = r.get_json() or {}
    b5 = fresh(Booking, data.get('booking_id') or 0)
    pre = Order.query.filter_by(booking_id=b5.id).first() if b5 else None
    g5 = fresh(GiftCard, g5.id)
    check(r.status_code == 201 and pre is not None and pre.payment_method == 'gift', 'the lounge pre-order is paid by the gift too')
    check(int(g5.balance) == 60000 - int(b5.final_price) - 10000, 'court and drinks both taken from the gift')
    conf = guest.get(data['confirmation_url']).get_data(as_text=True)
    check(get_translation('ws_pre_paid_gift', 'en') in conf, 'the confirmation says the drinks are paid')
    stock_before = fresh(Product, drink_id).stock
    boss.post(f'/admin/api/booking/{b5.id}/status', json={'status': 'cancelled'})
    g5 = fresh(GiftCard, g5.id)
    check(int(g5.balance) == 60000 and fresh(Order, pre.id).status == 'cancelled', 'cancelling it gives back the court and the drinks')
    check(fresh(Product, drink_id).stock == stock_before + 2, 'and puts the drinks back in stock')
    r = book(gift(40000).code, 20, items=[{'id': drink_id, 'qty': 1}])
    check(r.status_code == 400 and 'Not enough' in r.get_json()['message'], 'the gift must cover the drinks as well')

    # a gift used up online opens again when the booking is cancelled
    g6 = gift(40000)
    data = book(g6.code, 21).get_json() or {}
    check(fresh(GiftCard, g6.id).status == 'used', 'a gift spent to the last dinar is used up')
    boss.delete(f'/admin/api/booking/{data.get("booking_id")}')
    g6 = fresh(GiftCard, g6.id)
    check(g6.status == 'active' and int(g6.balance) == 40000, 'deleting the booking opens the gift again with its value')
    check(GiftUse.query.filter_by(gift_id=g6.id, kind='online').first().booking_id is None, 'the history stays after the booking is gone')

    # a gift cancelled since then opens again with only the booking's value
    g7 = gift(70000)
    data = book(g7.code, 22).get_json() or {}
    paid = int(fresh(Booking, data['booking_id']).final_price)
    gs.cancel(fresh(GiftCard, g7.id), 'Buyer asked', user_id=admin_id, method='cash')
    check(fresh(GiftCard, g7.id).status == 'cancelled', 'the rest of the gift was refunded')
    boss.post(f'/admin/api/booking/{data["booking_id"]}/status', json={'status': 'cancelled'})
    g7 = fresh(GiftCard, g7.id)
    check(g7.status == 'active' and int(g7.balance) == paid, 'a cancelled gift opens again with just the booking value')

    # ---- 7. pay a store order with a gift ----
    def order(code, qty=2):
        unlock()
        with guest.client.session_transaction() as tx:
            tx['cart'] = [{'product_id': drink_id, 'quantity': qty}]
        return guest.post('/store/place-order', data={'customer_name': 'Store Guest', 'customer_phone': '07504445566',
                                                      'delivery_method': 'pickup', 'payment': 'gift', 'gift_code': code})

    with guest.client.session_transaction() as tx:
        tx['cart'] = [{'product_id': drink_id, 'quantity': 1}]
    check('value="gift"' in guest.get('/store/checkout').get_data(as_text=True), 'the checkout offers the gift card')
    g8 = gift(15000)
    r = order(g8.code, qty=4)
    check(r.status_code == 302 and '/checkout' in r.headers['Location'] and fresh(GiftCard, g8.id).balance == 15000
          and Order.query.filter_by(customer_phone='07504445566').count() == 0, 'a gift that does not cover the order: refused')
    r = order(g8.code, qty=2)
    o = Order.query.filter_by(customer_phone='07504445566').first()
    g8 = fresh(GiftCard, g8.id)
    check(r.status_code == 302 and o is not None and o.payment_method == 'gift' and int(g8.balance) == 5000,
          'paid by gift: the order is saved and the gift pays it')
    check(GiftUse.query.filter_by(gift_id=g8.id, kind='online').first().order_id == o.id, 'the gift use is linked to the order')
    body = guest.get(f'/store/order-success/{o.id}').get_data(as_text=True)
    check('Paid with your gift card' in body and '5,000' in body, 'the order page says it is paid and what is left')
    body = boss.get(f'/admin/order/{o.id}').get_data(as_text=True)
    check('Paid online with a gift card' in body and g8.number in body, 'Admin > Order shows the gift that paid it')
    check(f'/admin/order/{o.id}' in boss.get(f'/admin/gifts?q={g8.number}').get_data(as_text=True),
          'the gift history links to the order')
    boss.post(f'/admin/api/order/{o.id}/status', json={'status': 'cancelled'})
    check(int(fresh(GiftCard, g8.id).balance) == 15000, 'a cancelled order puts the value back on the gift')
    r = boss.post(f'/admin/api/order/{o.id}/status', json={'status': 'pending'})
    check(r.status_code == 400 and fresh(Order, o.id).status == 'cancelled', 'a refunded gift order cannot be reopened')

    # ---- 8. reports ----
    start = datetime.combine(today, datetime.min.time())
    end = datetime.combine(today, datetime.max.time())
    rep = gs.money_report(start, end, today)
    online = sum(float(u.amount) for u in GiftUse.query.filter(GiftUse.kind.in_(('online', 'online_back')),
                                                                  GiftUse.created_at >= start).all())
    check('used_online' in rep and rep['used_online'] == online, 'the money report counts gifts spent online')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
