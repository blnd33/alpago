"""Selling a gift card at the counter: created already paid, its code works at the till, and it counts as gift money.

    py tests/test_gift_counter.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp()
db_copy = os.path.join(tmp, 'gift_counter.db')
shutil.copy(os.path.join(ROOT, 'instance', 'alpago.db'), db_copy)
os.environ['DATABASE_URL'] = 'sqlite:///' + db_copy.replace('\\', '/')
os.environ['ENABLE_SCHEDULER'] = 'false'

from app import create_app, db  # noqa: E402
from app.models import User  # noqa: E402
from app.models.gift_card import GiftCard  # noqa: E402
from app.models.site_content import SiteOption  # noqa: E402
from app.services import gift_service as gs  # noqa: E402
from app.services import site_content  # noqa: E402

app = create_app('development')
app.config.update(WTF_CSRF_ENABLED=False, TESTING=True)

failures = []


def check(cond, label):
    print(('ok  ' if cond else 'FAIL'), label)
    if not cond:
        failures.append(label)


def form(**kw):
    data = dict(amount='50000', to_name='Sara', from_name='Ali', message='Happy birthday', phone='',
                style='espresso', method='cash')
    data.update(kw)
    return data


with app.app_context():
    admin = User.query.filter_by(role='super_admin').first()
    db.session.merge(SiteOption(key='x_gifts_on', value='1'))
    db.session.commit()
    site_content.forget()
    today = date.today()
    start, end = datetime.combine(today, datetime.min.time()), datetime.combine(today, datetime.max.time())
    base = gs.money_report(start, end)

    c = app.test_client()
    with c.session_transaction() as tx:
        tx['_user_id'] = str(admin.id)

    # ---- the page ----
    body = c.get('/admin/gifts').get_data(as_text=True)
    check('action="/admin/gifts/sell"' in body and 'name="amount_custom"' in body, 'Gift cards page has the sell form')
    check('id="giftSell" open' not in body.replace('  ', ' '), 'sell form starts closed')
    check('/admin/gifts' in c.get('/pos/').get_data(as_text=True), 'POS bar links to Gift cards')

    # ---- a sale ----
    n0 = GiftCard.query.count()
    r = c.post('/admin/gifts/sell', data=form())
    check(r.status_code == 302 and 'new=' in r.headers['Location'], 'sale redirects to the new gift')
    g = GiftCard.query.order_by(GiftCard.id.desc()).first()
    check(GiftCard.query.count() == n0 + 1, 'one gift created')
    check(g.status == 'active' and g.balance == 50000 and g.amount == 50000, 'gift is paid and full')
    check(g.paid_method == 'cash' and g.paid_by_id == admin.id and g.paid_at, 'who and how it was paid is kept')
    check(g.expires_on and g.expires_on > today, 'gift has an expiry date')
    check(g.style == 'espresso' and g.to_name == 'Sara' and g.from_name == 'Ali' and g.buyer_phone == '',
          'names, design and empty phone kept')
    body = c.get(r.headers['Location']).get_data(as_text=True)
    check('table-success' in body and g.code in body, 'list highlights the new gift')
    check(c.get(f'/gift/{g.token}').status_code == 200, 'gift page opens to print or send')

    j = c.post('/pos/gift/lookup', json={'code': g.code}).get_json()
    check(j and j.get('success') and j['gift']['balance'] == 50000, 'code works at the till straight away')

    # ---- other amount, card ----
    r = c.post('/admin/gifts/sell', data=form(amount='other', amount_custom='75,000', method='card', phone='0750 123 4567'))
    g2 = GiftCard.query.order_by(GiftCard.id.desc()).first()
    check(g2.amount == 75000 and g2.paid_method == 'card' and g2.buyer_phone == '0750 123 4567',
          'other amount and card payment')

    # ---- refusals ----
    for label, bad in [('amount too small', form(amount='5000')),
                       ('amount not in thousands', form(amount='other', amount_custom='12500')),
                       ('amount too big', form(amount='other', amount_custom='5000000')),
                       ('no amount', form(amount='other', amount_custom='')),
                       ('no name for', form(to_name='  ')),
                       ('no name from', form(from_name='')),
                       ('short phone', form(phone='123')),
                       ('no method', form(method='')),
                       ('method not cash or card', form(method='gift'))]:
        n = GiftCard.query.count()
        r = c.post('/admin/gifts/sell', data=bad)
        check(r.status_code == 302 and 'sell=1' in r.headers['Location'] and GiftCard.query.count() == n,
              f'refused: {label}')
    body = c.get('/admin/gifts?sell=1').get_data(as_text=True)
    check('id="giftSell" open' in body, 'form opens again after a refusal')

    # ---- money report ----
    rep = gs.money_report(start, end)
    check(rep['sold'] == base['sold'] + 2 and rep['money_in'] == base['money_in'] + 125000, 'report counts both sales')
    check(rep['cash'] == base['cash'] + 50000 and rep['card'] == base['card'] + 75000, 'report splits cash and card')

    # ---- switched off ----
    db.session.merge(SiteOption(key='x_gifts_on', value='0'))
    db.session.commit()
    site_content.forget()
    n = GiftCard.query.count()
    c.post('/admin/gifts/sell', data=form())
    check(GiftCard.query.count() == n, 'no sale when gift cards are off')
    check('action="/admin/gifts/sell"' not in c.get('/admin/gifts').get_data(as_text=True), 'no sell form when off')
    site_content.forget()
    check('/admin/gifts"' not in c.get('/pos/').get_data(as_text=True), 'no POS link when off')

print()
print('FAILURES:', len(failures))
shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if failures else 0)
