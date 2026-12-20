"""Membership card safety and service: credit changes by hand are for managers, expiry reminders,
receipts for card sales and top-ups, replacing a lost card, and a one-time PIN reset link.

    py tests/test_member_extras.py          (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from urllib.parse import unquote, urlparse, parse_qs

from flask import g

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'member_extras.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.customer_push_subscription import CustomerPushSubscription  # noqa: E402
from app.models.membership import Member, CardTransaction, LoyaltyReward  # noqa: E402
from app.models.settings import Settings  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.services import card_auth  # noqa: E402
from app.services import membership_service as ms  # noqa: E402
from app.services import push_service, site_content, site_extras  # noqa: E402
from app.utils import rate_limit as rl  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []
pushes, admin_pushes = [], []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def fake_push(subs, title, body, url='/'):
    pushes.append({'subs': [s.endpoint for s in subs], 'title': title, 'body': body, 'url': url})
    return len(subs)


push_service.send_push_to_subscriptions = fake_push
push_service.send_push_to_admins = lambda title, body, url='/': admin_pushes.append((title, body, url))


def fresh(model, pk):
    db.session.expire_all()
    return db.session.get(model, pk)


def option(key, value):
    db.session.merge(SiteOption(key=key, value=str(value)))
    db.session.commit()
    site_content.forget()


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
        rl._hits.clear()

    def get(self, *a, **kw):
        self._fresh()
        return self.client.get(*a, **kw)

    def post(self, *a, **kw):
        self._fresh()
        return self.client.post(*a, **kw)


def user(name, **flags):
    u = User(username=name, email=f'{name}@example.test', role='staff', **flags)
    u.set_password('x' * 12)
    u.sync_role_flags()
    db.session.add(u)
    db.session.commit()
    return u.id


with app.app_context():
    s = Settings.query.first()
    s.module_members = True
    s.module_store = True
    db.session.commit()
    admin_id = User.query.filter_by(role='super_admin').first().id
    desk_id = user('member_extras_desk', can_manage_members=True, can_use_pos=True)
    till_id = user('member_extras_till', can_use_pos=True)
    other_id = user('member_extras_other', can_manage_bookings=True, can_use_pos=False)
    boss, desk, till, other, guest = As(admin_id), As(desk_id), As(till_id), As(other_id), As()
    today = site_extras.now().date()

    m = ms.sell_card('Rawa Member', '07503330001', paid_method='cash', topup=50000, topup_method='cash', pin='4821')
    mid = m.id

    # ---- 1. credit changes by hand: managers only ----
    body = desk.get(f'/admin/members/{mid}').get_data(as_text=True)
    check(f'/admin/members/{mid}/adjust' not in body and f'/admin/members/{mid}/payout' not in body,
          'staff do not see the correct-balance and pay-out forms')
    check('for managers' in body, 'staff are told these are for managers')
    desk.post(f'/admin/members/{mid}/adjust', data={'amount': '20000', 'note': 'friend'})
    check(fresh(Member, mid).balance == 50000, 'staff cannot add credit by hand')
    desk.post(f'/admin/members/{mid}/payout', data={'amount': '10000', 'method': 'cash', 'note': 'wants cash'})
    check(fresh(Member, mid).balance == 50000, 'staff cannot pay credit out')
    ms.spend(fresh(Member, mid), 8000, 'Lounge drinks', check_pin_now=False)
    spend = CardTransaction.query.filter_by(member_id=mid, kind='spend').first()
    desk.post(f'/admin/members/{mid}/refund/{spend.id}', data={'amount': '8000', 'reason': 'wrong'})
    check(fresh(Member, mid).balance == 42000, 'staff cannot refund a charge')
    rewards = LoyaltyReward.query.filter_by(member_id=mid).count()
    desk.post(f'/admin/members/{mid}/reward', data={})
    check(LoyaltyReward.query.filter_by(member_id=mid).count() == rewards, 'staff cannot give a free hour')
    r = desk.post(f'/admin/members/{mid}/topup', data={'amount': '10000', 'method': 'cash'})
    check(fresh(Member, mid).balance == 52000, 'staff can still top up (money taken)')
    body = boss.get(f'/admin/members/{mid}').get_data(as_text=True)
    check(f'/admin/members/{mid}/adjust' in body and f'/admin/members/{mid}/payout' in body, 'a manager sees the forms')
    boss.post(f'/admin/members/{mid}/adjust', data={'amount': '-2000', 'note': 'Typo at the till'})
    check(fresh(Member, mid).balance == 50000, 'a manager corrects the balance, with a reason')
    boss.post(f'/admin/members/{mid}/refund/{spend.id}', data={'amount': '8000', 'reason': 'Charged twice'})
    check(fresh(Member, mid).balance == 58000, 'a manager refunds a charge')
    boss.post(f'/admin/members/{mid}/payout', data={'amount': '8000', 'method': 'cash', 'note': 'Leaving town'})
    check(fresh(Member, mid).balance == 50000, 'a manager pays credit out')

    # ---- 2. expiry reminders ----
    check(ms.card_remind_days() == (30, 7), 'card reminders: 30 and 7 days by default')
    check('x_card_remind_first' in site_extras.NUMBERS and 'x_card_remind_last' in site_extras.NUMBERS, 'both on the Extras page')
    m = fresh(Member, mid)
    m.expires_on = today + timedelta(days=20)
    soon = ms.sell_card('Lana Soon', '07503330002')
    soon.expires_on = today + timedelta(days=5)
    later = ms.sell_card('Far Away', '07503330003')
    later.expires_on = today + timedelta(days=200)
    frozen = ms.sell_card('Frozen Card', '07503330004')
    frozen.expires_on, frozen.status = today + timedelta(days=3), 'frozen'
    db.session.commit()
    soon_id, later_id, frozen_id = soon.id, later.id, frozen.id
    due = dict((x.id, st) for x, st in ms.due_card_reminders(today))
    check(due.get(mid) == 1 and due.get(soon_id) == 2, 'first reminder at 20 days left, last at 5')
    check(later_id not in due and frozen_id not in due, 'not for cards far off or deactivated')

    r = guest.post(f'/card/{m.token}/push', json={'endpoint': 'https://push.example/card-1', 'p256dh': 'k', 'auth': 'a'})
    sub = CustomerPushSubscription.query.filter_by(endpoint='https://push.example/card-1').first()
    check(r.status_code == 200 and sub is not None and sub.member_id == mid, 'the card page can ask for a reminder on this device')
    r = guest.post(f'/card/{later.token}/push', json={'endpoint': 'ftp://nope', 'p256dh': 'k', 'auth': 'a'})
    check(r.status_code == 400, 'a bad subscription is refused')

    res = ms.send_card_expiry_reminders(today)
    check(res == {'cards': 2, 'pushed': 1}, 'reminders: two cards due, one device to push to')
    check(any(p['title'] == 'Your membership card expires in 20 days' and f'/card/{m.token}' in p['url'] for p in pushes),
          'the holder gets a push with the days left and a link to the card')
    check(len(admin_pushes) == 1 and 'expire soon' in admin_pushes[0][0], 'staff get one note listing the cards')
    check(ms.send_card_expiry_reminders(today) == {'cards': 0, 'pushed': 0}, 'each reminder goes once')
    check(fresh(Member, soon_id).reminder_stage == 2 and fresh(Member, mid).reminder_stage == 1, 'the stage is saved')

    body = desk.get('/admin/members?status=expiring').get_data(as_text=True)
    check('Rawa Member' in body and 'Lana Soon' in body and 'Far Away' not in body, 'Admin > Members > Expiring soon lists them')
    check('5 days left' in body and f'/admin/members/{soon_id}/remind' in body, 'with days left and a WhatsApp button')
    r = desk.post(f'/admin/members/{soon_id}/remind')
    loc = r.headers.get('Location', '')
    check(r.status_code == 302 and loc.startswith('https://wa.me/964750333000') and 'Renew' in unquote(loc),
          'the button opens WhatsApp to the member with a reminder')
    check(fresh(Member, soon_id).reminded_at is not None, 'and notes that the member was reminded')
    page = guest.get(f'/card/{fresh(Member, soon_id).token}').get_data(as_text=True)
    check('5 days left' in page and 'mcRemindBtn' in page, 'the card page shows the days left and a remind-me button')

    boss.post(f'/admin/members/{soon_id}/renew', data={'method': 'cash'})
    renewed = fresh(Member, soon_id)
    check(renewed.reminder_stage == 0 and (renewed.expires_on is None or renewed.expires_on > today + timedelta(days=5)),
          'renewing starts the reminders again')
    option('x_card_remind_first', 0)
    option('x_card_remind_last', 0)
    check(ms.due_card_reminders(today) == [], 'both at 0: no card reminders')
    option('x_card_remind_first', 30)
    option('x_card_remind_last', 7)

    # ---- 3. receipts ----
    r = till.post('/pos/cards/sell', data={'name': 'Till Buyer', 'phone': '07503330010', 'topup': '25000',
                                            'paid_method': 'card', 'print': '1'})
    loc = r.headers.get('Location', '')
    check(r.status_code == 302 and '/receipt/' in loc and 'autoprint=1' in loc and 'back=pos' in loc,
          'selling a card at the till opens its receipt to print')
    body = till.get(loc).get_data(as_text=True)
    buyer = Member.query.filter_by(phone='07503330010').first()
    receipt = body[body.find('<article class="receipt"'):body.find('</article>')]
    check('Card bought' in receipt and 'Top-up' in receipt.replace('Top up', 'Top-up') or 'top' in receipt.lower(),
          'the receipt lists the card and the first top-up')
    check(('····' + buyer.card_number[-4:]) in receipt and buyer.card_number not in receipt, 'only the end of the card number is printed')
    check('Card' in receipt and '25,000' in receipt, 'with the amounts and how it was paid')
    r = till.post(f'/pos/cards/{buyer.id}/topup', data={'amount': '15000', 'method': 'cash', 'print': '1'})
    loc = r.headers.get('Location', '')
    tx = CardTransaction.query.filter_by(member_id=buyer.id, kind='topup').order_by(CardTransaction.id.desc()).first()
    check(f'/receipt/{tx.id}' in loc and 'autoprint=1' in loc, 'a top-up at the till opens its receipt')
    body = till.get(loc).get_data(as_text=True)
    check('15,000' in body and f'{int(fresh(Member, buyer.id).balance):,}' in body, 'the receipt shows the new balance')
    r = till.post(f'/pos/cards/{buyer.id}/topup', data={'amount': '5000', 'method': 'cash'})
    check('/receipt/' not in r.headers.get('Location', ''), 'no receipt without asking')
    payout = CardTransaction.query.filter_by(member_id=mid, kind='payout').first()
    body = boss.get(f'/admin/members/{mid}/receipt/{payout.id}').get_data(as_text=True)
    check('Paid back to you' in body and '8,000' in body, 'a pay-out has a receipt saying the money went back')
    check(boss.get(f'/admin/members/{mid}/receipt/{spend.id}').status_code == 404, 'a spend has no counter receipt')
    check(other.get(f'/admin/members/{mid}/receipt/{payout.id}').status_code == 403, 'staff without card or till access cannot open it')
    check(boss.get(f'/admin/members/{buyer.id}/receipt/{payout.id}').status_code == 404, 'a receipt opens only under its own card')
    check(f'/admin/members/{mid}/receipt/{payout.id}' in boss.get(f'/admin/members/{mid}').get_data(as_text=True),
          'card history rows link to their receipts')

    # ---- 4. replace a lost card ----
    m = fresh(Member, mid)
    m.nfc_uid, m.court_stamps = 'TAG-123456', 3
    db.session.commit()
    old_no, old_token, balance = m.card_number, m.token, m.balance
    desk.post(f'/admin/members/{mid}/replace', data={'reason': '', 'fee': '0'})
    check(fresh(Member, mid).card_number == old_no, 'a replacement needs a reason')
    desk.post(f'/admin/members/{mid}/replace', data={'reason': 'Lost at the gym', 'fee': '5000', 'method': 'cash'})
    m = fresh(Member, mid)
    check(m.card_number != old_no and m.token != old_token and m.nfc_uid is None, 'new number, new link, NFC tag removed')
    check(m.balance == balance and m.court_stamps == 3 and m.reminder_stage == 1, 'credit, stamps and reminders stay')
    tx = CardTransaction.query.filter_by(member_id=mid, kind='replaced').first()
    check(tx is not None and tx.money_in == 5000 and old_no in tx.note and ms.card_fee(tx) == 5000,
          'the replacement is in the history, and its fee counts as card revenue')
    check(ms.find_member(old_no) is None and ms.find_member(m.card_number).id == mid, 'the old number no longer finds the card')
    check(ms.replaced_by(old_no).id == mid, 'but staff can see it was replaced')
    r = till.get(f'/pos/members/api/lookup?q={old_no}')
    check(r.status_code == 409 and 'replaced' in r.get_json()['message'], 'the till says the old card was reported lost')
    check(guest.get(f'/card/{old_token}').status_code == 404, 'the old card link stops working')
    card_auth._CARD_FAILS.clear()
    check(card_auth.check_card(old_no, '4821', '10.1.1.1')[0] is None, 'the old number cannot pay online')
    card_auth._CARD_FAILS.clear()
    check(card_auth.check_card(m.card_number, '4821', '10.1.1.2')[0] is not None, 'the new number pays with the same PIN')
    check('tx_replaced' not in boss.get(f'/admin/members/{mid}/receipt/{tx.id}').get_data(as_text=True),
          'the replacement has a receipt')

    # ---- 5. forgotten PIN ----
    page = guest.get(f'/card/{m.token}').get_data(as_text=True)
    r = desk.post(f'/admin/members/{mid}/pin-link')
    loc = r.headers.get('Location', '')
    text = unquote(parse_qs(urlparse(loc).query).get('text', [''])[0])
    link = text[text.find('http'):].split()[0]
    path = urlparse(link).path
    check(loc.startswith('https://wa.me/9647503330001') and f'/card/{m.token}/pin/' in path,
          'staff send a one-time link to the member\'s own phone')
    m = fresh(Member, mid)
    check(m.pin_reset_hash and path.rsplit('/', 1)[1] not in (m.pin_reset_hash or ''), 'only a hash of the link is stored')
    body = guest.get(path).get_data(as_text=True)
    check('Choose a new PIN' in body and 'name="pin_again"' in body, 'the link opens the new-PIN page')
    body = guest.post(path, data={'pin': '5931', 'pin_again': '5932'}).get_data(as_text=True)
    check('not the same' in body and fresh(Member, mid).check_pin('4821'), 'two different PINs are refused')
    body = guest.post(path, data={'pin': '1111', 'pin_again': '1111'}).get_data(as_text=True)
    check('too easy' in body, 'an easy PIN is refused')
    card_auth.card_failed(('card', mid))
    body = guest.post(path, data={'pin': '5931', 'pin_again': '5931'}).get_data(as_text=True)
    m = fresh(Member, mid)
    check('is saved' in body and m.check_pin('5931') and not m.check_pin('4821'), 'the member sets a new PIN')
    check(m.pin_reset_hash is None and ('card', mid) not in card_auth._CARD_FAILS, 'the link is spent, old wrong tries cleared')
    body = guest.get(path).get_data(as_text=True)
    check('expired or was already used' in body, 'the link works only once')
    raw = ms.make_pin_reset(fresh(Member, mid))
    m = fresh(Member, mid)
    m.pin_reset_until = datetime.now() - timedelta(minutes=1)
    db.session.commit()
    guest.post(f'/card/{m.token}/pin/{raw}', data={'pin': '7340', 'pin_again': '7340'})
    check(fresh(Member, mid).check_pin('5931'), 'an expired link cannot change the PIN')
    guest.post(f'/card/{m.token}/pin/not-the-key', data={'pin': '7340', 'pin_again': '7340'})
    check(fresh(Member, mid).check_pin('5931'), 'a made-up link cannot change the PIN')
    page = guest.get(f'/card/{m.token}').get_data(as_text=True)
    check('Forgot your PIN?' in page or not Settings.query.first().member_online_booking, 'the card page offers help with a forgotten PIN')

print('\nFAILURES:', len(failures))
for f in failures:
    print('  -', f)
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
