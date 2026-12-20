"""Gift expiry reminders: which gifts are due, a push to the person holding the gift (in their
language), one note to the staff, the Expiring soon list and the WhatsApp reminder to the buyer.

    py tests/test_gift_reminders.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from urllib.parse import unquote

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'gift_reminders.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from flask import g as flask_g  # noqa: E402

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.customer_push_subscription import CustomerPushSubscription  # noqa: E402
from app.models.gift_card import GiftCard  # noqa: E402
from app.models.notification import Notification  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import push_service, site_content  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []
pushes, admin_pushes = [], []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


# no real pushes: record what would be sent
def fake_push(subs, title, body, url='/'):
    pushes.append({'subs': [s.endpoint for s in subs], 'title': title, 'body': body, 'url': url})
    return len(subs)


push_service.send_push_to_subscriptions = fake_push
push_service.send_push_to_admins = lambda title, body, url='/': admin_pushes.append((title, body, url))


def gift(amount, days_left, phone='0750 123 4567', paid=True):
    g = gs.sell_at_counter(amount, 'ivory', 'Sara', 'Ali', None, phone, 'cash')
    if not paid:
        g.status, g.balance, g.paid_at = 'unpaid', 0, None
    g.expires_on = today + timedelta(days=days_left)
    db.session.commit()
    return g


def fresh(pk):
    db.session.expire_all()
    return db.session.get(GiftCard, pk)


class As:
    """A test client; the clients share this app context, so drop the cached user first."""

    def __init__(self, user_id=None, lang=None):
        self.client = app.test_client()
        with self.client.session_transaction() as tx:
            if user_id:
                tx['_user_id'] = str(user_id)
                tx['_fresh'] = True
            if lang:
                tx['lang'] = lang

    def _fresh(self):
        flask_g.pop('_login_user', None)
        site_content.forget()

    def get(self, *a, **kw):
        self._fresh()
        return self.client.get(*a, **kw)

    def post(self, *a, **kw):
        self._fresh()
        return self.client.post(*a, **kw)


def sub_json(n):
    return {'endpoint': f'https://push.example.test/{n}', 'p256dh': 'k' * 20, 'auth': 'a' * 10}


with app.app_context():
    db.session.merge(SiteOption(key='x_gifts_on', value='1'))
    db.session.commit()
    site_content.forget()
    from app.services import site_extras
    today = site_extras.now().date()
    admin_id = User.query.filter_by(role='super_admin').first().id
    boss, guest_ar, guest_en = As(admin_id), As(lang='ar'), As(lang='en')

    far = gift(40000, 40)          # not yet
    month = gift(50000, 20)        # the "a month left" reminder
    week = gift(60000, 5)          # first seen with a week left: only the last reminder
    last = gift(30000, 0)          # last day
    nophone = gift(20000, 10, phone='')
    expired = gift(25000, -1)
    used = gift(10000, 10)
    gs.use(used, 10000, note='All')
    unpaid = gift(40000, 10, paid=False)
    cancelled = gift(40000, 10)
    gs.cancel(cancelled, 'Changed mind')

    # ---- which gifts are due ----
    due = {g.id: stage for g, stage in gs.due_reminders(today)}
    check(due == {month.id: 1, week.id: 2, last.id: 2, nophone.id: 1}, 'due: a month left -> 1, a week or less -> 2, nothing else')
    check([g.id for g in gs.expiring(today=today)] == [last.id, week.id, nophone.id, month.id], 'expiring soonest first')
    check(month.days_left(today) == 20 and last.days_left(today) == 0, 'days left')

    # ---- the person holding the gift asks for a reminder ----
    r = guest_ar.post(f'/gift/{month.token}/push', json=sub_json(1))
    j = r.get_json()
    s1 = CustomerPushSubscription.query.filter_by(endpoint=sub_json(1)['endpoint']).first()
    check(r.status_code == 200 and j['success'] and s1 and s1.gift_card_id == month.id and s1.lang == 'ar',
          'device signs up on the gift page, with its language')
    guest_en.post(f'/gift/{month.token}/push', json=sub_json(2))
    guest_en.post(f'/gift/{month.token}/push', json=sub_json(2))
    check(CustomerPushSubscription.query.filter_by(gift_card_id=month.id).count() == 2, 'the same device signs up once')
    check(guest_en.post(f'/gift/{expired.token}/push', json=sub_json(3)).status_code == 400, 'no sign-up on an expired gift')
    check(guest_en.post(f'/gift/{unpaid.token}/push', json=sub_json(4)).status_code == 400, 'no sign-up on an unpaid gift')
    check(guest_en.post(f'/gift/{month.token}/push', json={'endpoint': 'x'}).status_code == 400, 'a broken sign-up is refused')

    page = guest_en.get(f'/gift/{month.token}').get_data(as_text=True)
    check('Only 20 days left to use it' in page and 'gcRemindBtn' in page, 'gift page: days left and Remind me')
    page = guest_en.get(f'/gift/{far.token}').get_data(as_text=True)
    check('days left' not in page and 'gcRemindBtn' in page, 'more than a month left: no warning, can still sign up')
    check('last day' in guest_en.get(f'/gift/{last.token}').get_data(as_text=True), 'last day shown')
    check('gcRemindBtn' not in guest_en.get(f'/gift/{expired.token}').get_data(as_text=True), 'no button on an expired gift')

    # ---- sending ----
    out = gs.send_expiry_reminders(today)
    check(out == {'gifts': 4, 'pushed': 2}, 'four gifts due, two devices reached')
    ar = [p for p in pushes if p['subs'] == [sub_json(1)['endpoint']]]
    en = [p for p in pushes if p['subs'] == [sub_json(2)['endpoint']]]
    check(len(ar) == 1 and ar[0]['title'] == 'تنتهي بطاقة هديتك خلال شهر' and '50,000 IQD' in ar[0]['body'],
          'the Arabic device gets the message in Arabic')
    check(len(en) == 1 and en[0]['title'] == 'Your gift card expires in a month'
          and month.expires_on.strftime('%d/%m/%Y') in en[0]['body'] and en[0]['url'] == f'/gift/{month.token}',
          'the English one in English, with the date and a link to the gift')
    check(fresh(month.id).reminder_stage == 1 and fresh(week.id).reminder_stage == 2 and fresh(far.id).reminder_stage == 0,
          'which reminder went out is saved')
    note = Notification.query.filter_by(type='gift_expiring').order_by(Notification.id.desc()).first()
    check(note and note.title == '4 gift cards expire soon' and note.url == '/admin/gifts?status=expiring'
          and '160,000 IQD' in note.message, 'staff get one note for all of them')
    check(len(admin_pushes) == 1, 'and one push')

    n_push, n_admin = len(pushes), len(admin_pushes)
    check(gs.send_expiry_reminders(today) == {'gifts': 0, 'pushed': 0} and len(pushes) == n_push
          and len(admin_pushes) == n_admin, 'running again sends nothing')

    later = today + timedelta(days=16)          # the month gift now has 4 days left
    out = gs.send_expiry_reminders(later)
    check(out['gifts'] == 2 and fresh(month.id).reminder_stage == 2 and fresh(far.id).reminder_stage == 1,
          'later: the last reminder for one, the first for the next (the rest have expired)')
    check(pushes[-1]['title'] == 'Your gift card expires this week' or pushes[-2]['title'] == 'Your gift card expires this week',
          'with the "this week" title')
    check(gs.send_expiry_reminders(later)['gifts'] == 0, 'and only once')

    db.session.merge(SiteOption(key='x_gifts_on', value='0'))
    db.session.commit()
    site_content.forget()
    soon = gift(40000, 3)
    check(gs.send_expiry_reminders(today)['gifts'] == 0 and fresh(soon.id).reminder_stage == 0,
          'nothing is sent when gift cards are off')
    db.session.merge(SiteOption(key='x_gifts_on', value='1'))
    db.session.commit()
    site_content.forget()

    # ---- staff: Expiring soon and the WhatsApp reminder ----
    body = boss.get('/admin/gifts?status=expiring').get_data(as_text=True)
    check(all(f'id="gift-{x.id}"' in body for x in (month, week, last, nophone, soon))
          and f'id="gift-{far.id}"' not in body and f'id="gift-{expired.id}"' not in body,
          'Expiring soon lists the gifts with a month or less left')
    check('Expiring soon <span class="alp-num">5</span>' in body, 'with its count')
    check('5 days left' in body and 'Last day today' in body, 'days left on each row')
    check(f'/admin/gifts/{month.id}/remind' in body and f'/admin/gifts/{nophone.id}/remind' not in body
          and 'No phone to remind' in body, 'WhatsApp button only when there is a phone')
    check(f'/admin/gifts/{far.id}/remind' not in boss.get('/admin/gifts').get_data(as_text=True),
          'no reminder button with more than a month left')

    r = boss.post(f'/admin/gifts/{week.id}/remind')
    loc = r.headers.get('Location', '')
    check(r.status_code == 302 and loc.startswith('https://wa.me/9647501234567?text='), 'opens WhatsApp to the buyer (964 number)')
    text = unquote(loc.split('text=', 1)[1])
    check('Sara' in text and '60,000 IQD' in text and week.code in text
          and week.expires_on.strftime('%d/%m/%Y') in text, 'with who it is for, what is left, the date and the code')
    check(fresh(week.id).reminded_at is not None, 'and notes that staff reminded them')
    check('Reminded ' in boss.get('/admin/gifts?status=expiring').get_data(as_text=True), 'shown on the list')
    r = boss.post(f'/admin/gifts/{nophone.id}/remind')
    check('wa.me' not in r.headers.get('Location', '') and fresh(nophone.id).reminded_at is None, 'no phone: refused')
    r = boss.post(f'/admin/gifts/{expired.id}/remind')
    check('wa.me' not in r.headers.get('Location', ''), 'an expired gift: refused')

    # ---- the booking reminder job leaves gift sign-ups alone ----
    from app.services.reminder_scheduler import check_and_send_reminders
    check_and_send_reminders(app)
    check(CustomerPushSubscription.query.filter_by(gift_card_id=month.id).count() == 2,
          'booking reminders do not delete gift sign-ups')

print()
print('FAILURES:', len(failures))
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
