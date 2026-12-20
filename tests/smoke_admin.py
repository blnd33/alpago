"""Smoke test: every admin/POS GET page renders for a super admin (and staff limits hold).

    py tests/smoke_admin.py            (uses a throwaway copy of instance/alpago.db)
"""
import os
import shutil
import sys
import re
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

    # Venue operations fixtures: closure, waitlist entry, recurring series, tournament, split bill
    from datetime import date, datetime, time, timedelta
    from app.models import CourtBlock, WaitlistEntry, Tournament, TournamentEntry, POSPayment
    from app.services.series_service import create as create_series
    from app.services.tournament_service import generate_draw
    from app.models.stadium import Stadium
    soon = date.today() + timedelta(days=5)
    db.session.add(CourtBlock(stadium_id=2, start_at=datetime.combine(soon, time(9)),
                              end_at=datetime.combine(soon, time(12)), reason='Smoke closure'))
    wl = WaitlistEntry(stadium_id=1, day=soon, start_hour=20, customer_name='Smoke Wait', customer_phone='07501230000')
    db.session.add(wl)
    series, _, _ = create_series(db.session.get(Stadium, 1), 'Smoke Group', '07507770000', soon + timedelta(days=1), 21, 1, 3)
    tour = Tournament(name='Smoke Americano', format='americano', day=soon, court_ids='1,2', status='open', entry_fee=10000)
    db.session.add(tour); db.session.flush()
    for i in range(8):
        db.session.add(TournamentEntry(tournament_id=tour.id, player1=f'Smoke P{i}', phone=f'0750000{i:04d}'))
    db.session.flush()
    generate_draw(tour, 3)
    split = POSSession(session_type='stadium', stadium_id=3, start_time=datetime.now() - timedelta(minutes=60),
                       end_time=datetime.now(), status='paid', payment_method='split', play_time_minutes=60,
                       play_time_price=40000, total_amount=40000)
    db.session.add(split); db.session.flush()
    db.session.add_all([POSPayment(session_id=split.id, payer='A', method='cash', amount=30000),
                        POSPayment(session_id=split.id, payer='B', method='card', amount=10000)])
    # Coach lessons: a coach teaching 17:00-20:00 every day, one pending online lesson
    from app.models import Coach
    from app.services import lesson_service
    coach = Coach(name='Smoke Coach', bio='Smoke bio', takes_lessons=True, lesson_price=30000, phone='07501239999')
    coach.set_weekly_hours({d: [17, 18, 19] for d in range(7)})
    coach.ensure_token()
    db.session.add(coach)
    db.session.commit()
    lesson = lesson_service.book(coach, soon, 18, 1, 'Smoke Player', '07501238888', level='beginner')
    coach_id, coach_token, lesson_id, lesson_token = coach.id, coach.schedule_token, lesson.id, lesson.token
    db.session.commit()
    wl_token, series_id, tour_id, split_id = wl.token, series.id, tour.id, split.id
    tour_match_id = tour.matches[0].id

    skip_prefix = ('/static', '/booking/', '/store/')
    pages = []
    for rule in app.url_map.iter_rules():
        if 'GET' not in rule.methods or rule.arguments:
            continue
        if not rule.rule.startswith(('/admin', '/pos', '/auth')):
            continue
        if any(x in rule.rule for x in ('/api/', 'logout', 'export', 'vapid', 'push/', 'live-data', 'barcode-image')):
            continue
        pages.append(rule.rule)
    pages += [f'/admin/booking/{booking_id}', f'/pos/receipt/{sess_id}', f'/admin/invoices/{sess_id}',
              f'/pos/session/{sess_id}', '/admin/bookings?date=2026-11-29', '/admin/api/timeline',
              f'/admin/recurring/{series_id}', f'/admin/tournaments/{tour_id}', f'/admin/tournaments/{tour_id}/edit',
              f'/pos/receipt/{split_id}', f'/admin/invoices/{split_id}', '/admin/waitlist?view=all',
              '/waitlist', f'/waitlist/{wl_token}', '/tournaments', f'/tournaments/{tour_id}',
              '/admin/api/live-dashboard', '/admin/dashboard/live-data', '/', '/sw.js', '/robots.txt', '/nope-404',
              f'/admin/coaches/{coach_id}/lessons', '/admin/lessons?view=pending', '/admin/lessons?view=past',
              '/admin/lessons?view=unpaid', f'/admin/lessons?coach_id={coach_id}',
              f'/admin/lessons/api/slots?coach_id={coach_id}&day={soon}&hours=2', '/admin/reports/monthly.pdf?month=2026-11',
              '/coaches', f'/coaches?coach_id={coach_id}', f'/lessons/{lesson_token}', f'/coach/{coach_token}',
              f'/api/coaches/{coach_id}/slots?day={soon}&hours=1', '/coach/not-a-token', '/training']

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    for url in sorted(set(pages)):
        check(c, url, expect=(404,) if url in ('/nope-404', '/coach/not-a-token') else (200, 302), label='[admin] ')

# Same pages in Arabic and Kurdish (exercises the L()/t() translation paths and RTL templates)
for lang in ('ar', 'ku'):
    with app.test_client() as c:
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
            sess_tx['lang'] = lang
        for url in sorted(set(pages)):
            if url.startswith(('/admin', '/pos', '/waitlist', '/tournaments', '/coaches', '/lessons/', f'/coach/{coach_token}')):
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

# Venue operations flows
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    from datetime import date, timedelta
    day = (date.today() + timedelta(days=5)).isoformat()
    slots = c.get(f'/booking/api/availability?stadium_id=2&date={day}').get_json() or []
    expect(any(x.get('is_blocked') and x['hour'] == 10 for x in slots), '[ops] closed court hour is unavailable')
    r = c.post('/booking/api/create-booking', json={'stadium_id': 2, 'date': day, 'start_hour': 10, 'duration_hours': 1,
                                                    'customer_name': 'X', 'customer_phone': '0750'})
    expect(r.status_code == 409, '[ops] booking a closed court is refused')
    r = c.post('/booking/api/create-booking', json={'stadium_id': 1, 'date': day, 'start_hour': 20, 'duration_hours': 1,
                                                    'customer_name': 'Holder', 'customer_phone': '07500000099'})
    held = (r.get_json() or {}).get('booking_id')
    r = c.post(f'/admin/api/booking/{held}/reject', json={'reason': 'smoke'})
    expect((r.get_json() or {}).get('waitlist_notified', 0) >= 1, '[ops] freed slot notifies the waitlist')
    r = c.post(f'/admin/tournaments/{tour_id}/matches/{tour_match_id}', data={'score_a': '14', 'score_b': '10'})
    with app.app_context():
        from app.models import TournamentMatch
        m = db.session.get(TournamentMatch, tour_match_id)
        expect(r.status_code == 302 and m.status == 'played' and m.tournament.status == 'live', '[ops] tournament score saved')
    r = c.post('/admin/api/recurring/preview', json={'stadium_id': '1', 'first_day': day, 'start_hour': '18',
                                                     'duration': '1', 'weeks': '4'})
    expect((r.get_json() or {}).get('success') and len(r.get_json()['rows']) == 4, '[ops] recurring preview')
    with app.app_context():
        s = db.session.get(POSSession, split_id)
        expect(s.payment_breakdown() == {'cash': 30000.0, 'card': 10000.0}, '[ops] split bill breakdown')

# Membership cards at the POS: attach, member prices, pay with credit, split, quick sale,
# prepaid online booking, returns to the card, top-up and selling at the counter.
with app.app_context():
    from datetime import date, datetime, time, timedelta
    from app.models import Product
    from app.models.membership import Member, MembershipPlan, CardTransaction, LoyaltyReward
    from app.services import membership_service as ms
    st = Settings.query.first()
    st.module_members = True
    st.loyalty_court_on = st.loyalty_lounge_on = True
    st.discount_percentage = 0  # keep happy hour out of the arithmetic below
    plan = MembershipPlan(name='Smoke Gold', price=50000, validity_days=365, court_discount=10, lounge_discount=20,
                          included_credit=0, style='olive')
    db.session.add(plan)
    prod = Product(name_ku='Smoke Water', name_en='Smoke Water', price=10000, stock=100, is_active=True, show_in_pos=True)
    db.session.add(prod)
    db.session.commit()
    mem = ms.sell_card('Card Smoke', '07509998877', plan=plan, topup=200000, pin='1234')
    mem_id, card_no, prod_id, prod_price = mem.id, mem.card_number, prod.id, float(prod.price or 0)
    court_price = float(db.session.get(Stadium, 1).price_per_hour or st.price_per_hour or 40000)
    # A court with no open bill for each flow
    for sid in (1, 2, 3):
        for open_s in POSSession.query.filter_by(stadium_id=sid, status='active').all():
            db.session.delete(open_s)
    db.session.commit()


def bal():
    with app.app_context():
        return float(db.session.get(Member, mem_id).balance)


def open_bill(c, stadium_id, card=None, minutes=70):
    c.post('/pos/start-session', data={'session_type': 'stadium', 'location_id': stadium_id, 'card': card or ''})
    with app.app_context():
        so = POSSession.query.filter_by(stadium_id=stadium_id, status='active').order_by(POSSession.id.desc()).first()
        so.start_time = datetime.now() - timedelta(minutes=minutes)
        db.session.commit()
        return so.id


with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True

    # 1. Scan the card when starting a court: member attached, page shows it
    sid = open_bill(c, 1, card=card_no)
    with app.app_context():
        expect(db.session.get(POSSession, sid).member_id == mem_id, '[cards] card attached when the session starts')
    r = c.post(f'/pos/session/{sid}/add-item', data={'product_id': prod_id, 'quantity': 2})
    body = c.get(f'/pos/session/{sid}').get_data(as_text=True)
    expect(card_no in body and 'data-method="credit"' in body, '[cards] bill page shows the card and card-credit payment')

    # 2. Wrong PIN is refused and nothing is charged
    before = bal()
    c.post(f'/pos/session/{sid}/close', data={'payment_method': 'credit', 'card_pin': '0000', 'manual_discount': '0'})
    with app.app_context():
        expect(db.session.get(POSSession, sid).status == 'active' and bal() == before, '[cards] wrong PIN refused, no charge')

    # 3. Right PIN: member prices, paid from credit, stamps
    r = c.post(f'/pos/session/{sid}/close', data={'payment_method': 'credit', 'card_pin': '1234', 'manual_discount': '0'})
    with app.app_context():
        so = db.session.get(POSSession, sid)
        products = prod_price * 2
        want_disc = round(2 * court_price * 0.10) + round(products * 0.20)
        want_total = 2 * court_price + products - want_disc
        expect(so.status == 'paid' and so.payment_method == 'credit', '[cards] bill paid with card credit')
        expect(abs(so.member_discount - want_disc) < 1 and abs(so.total_amount - want_total) < 1,
               f'[cards] member discount {so.member_discount} (want {want_disc}), total {so.total_amount} (want {want_total})')
        expect(abs((before - bal()) - so.total_amount) < 1 and abs(ms.pos_credit_paid(so) - so.total_amount) < 1,
               '[cards] credit taken equals the bill')
        expect(db.session.get(Member, mem_id).court_stamps == 1, '[cards] court stamp added')
        expect(so.payment_breakdown() == {'credit': so.total_amount}, '[cards] reports see the credit payment')
    rc = c.get(f'/pos/receipt/{sid}').get_data(as_text=True)
    expect(card_no in rc, '[cards] receipt shows the card')
    # paying the same bill twice does nothing
    b2 = bal()
    c.post(f'/pos/session/{sid}/close', data={'payment_method': 'credit', 'card_pin': '1234'})
    expect(bal() == b2, '[cards] a paid bill cannot be charged again')

    # 4. Split: part cash, part card credit
    sid2 = open_bill(c, 2, minutes=30)
    r = c.post(f'/pos/session/{sid2}/member', json={'q': '07509998877'}, headers={'Accept': 'application/json'})
    expect((r.get_json() or {}).get('success'), '[cards] attach by phone number')
    b2 = bal()
    with app.app_context():
        so = db.session.get(POSSession, sid2)
        total2 = court_price - round(court_price * 0.10)
    c.post(f'/pos/session/{sid2}/close', data={
        'payment_method': 'split', 'card_pin': '1234', 'split_payer': ['A', 'B'], 'split_method': ['cash', 'credit'],
        'split_amount': [str(int(total2 - 10000)), '10000']})
    with app.app_context():
        so = db.session.get(POSSession, sid2)
        expect(so.status == 'paid' and abs((b2 - bal()) - 10000) < 1, '[cards] split takes only the credit part from the card')
        expect(abs(so.payment_breakdown().get('credit', 0) - 10000) < 1, '[cards] split breakdown has the credit part')

    # 5. Not enough credit is refused
    with app.app_context():
        m = db.session.get(Member, mem_id)
        ms.adjust(m, -(m.balance - 1000), 'smoke: almost empty')
    sid3 = open_bill(c, 3, card=card_no)
    c.post(f'/pos/session/{sid3}/close', data={'payment_method': 'credit', 'card_pin': '1234'})
    with app.app_context():
        expect(db.session.get(POSSession, sid3).status == 'active', '[cards] not enough credit is refused')
        m = db.session.get(Member, mem_id)
        ms.adjust(m, 200000, 'smoke: refill')

    # 6. Free hour reward on the bill
    with app.app_context():
        db.session.add(LoyaltyReward(member_id=mem_id, kind='court_hour'))
        db.session.commit()
    c.post(f'/pos/session/{sid3}/close', data={'payment_method': 'cash', 'use_free_hour': '1'})
    with app.app_context():
        so = db.session.get(POSSession, sid3)
        expect(so.status == 'paid' and so.total_amount < 2 * court_price - 1 and
               LoyaltyReward.query.filter_by(member_id=mem_id, status='used', pos_session_id=sid3).count() == 1,
               '[cards] free hour used on the bill')

    # 7. Quick sale with the lounge discount, paid from credit
    r = c.get(f'/pos/members/api/lookup?q={card_no}')
    expect((r.get_json() or {}).get('member', {}).get('lounge_pct') == 20, '[cards] quick-sale card lookup')
    b3 = bal()
    r = c.post('/pos/quick-sale/checkout', json={'items': [{'product_id': prod_id, 'quantity': 1}], 'payment_method': 'credit',
                                                 'member_id': mem_id, 'card_pin': '1234'})
    d = r.get_json() or {}
    want = prod_price - round(prod_price * 0.20)
    expect(d.get('success') and abs(d.get('total', 0) - want) < 1 and abs((b3 - bal()) - want) < 1,
           '[cards] quick sale: lounge discount and paid from credit')
    qs_id = d.get('session_id')
    r = c.post('/pos/quick-sale/checkout', json={'items': [{'product_id': prod_id, 'quantity': 1}], 'payment_method': 'credit',
                                                 'member_id': mem_id, 'card_pin': '9999'})
    expect(r.status_code == 400, '[cards] quick sale wrong PIN refused')

    # 8. Return a quick-sale item to the card, then undo it
    if qs_id and prod_price:
        with app.app_context():
            item = db.session.get(POSSession, qs_id).get_all_items()[0]
            item_id = item.id
        b4 = bal()
        c.post(f'/admin/invoices/{qs_id}/return', data={'mode': 'partial', f'qty_{item_id}': '1', 'refund_method': 'credit'})
        with app.app_context():
            from app.models.pos_return import POSReturn
            ret = POSReturn.query.filter_by(session_id=qs_id).first()
            expect(ret is not None and abs((bal() - b4) - want) < 1, '[cards] return refunded to the card')
            ret_id = ret.id if ret else None
        if ret_id:
            c.post(f'/admin/invoices/return/{ret_id}/undo')
            expect(abs(bal() - b4) < 1, '[cards] undoing the return takes the credit back')

    # 9. Prepaid online booking: linked when the card is scanned, its hour is not charged again
    with app.app_context():
        now = datetime.now()
        from app.models.booking import Booking as B
        bk = B(stadium_id=1, customer_name='Card Smoke', customer_phone='07509998877', date=now.date(),
               start_time=time(now.hour), end_time=time((now.hour + 1) % 24), duration_hours=1,
               original_price=court_price, final_price=court_price, status='confirmed', source='member',
               member_id=mem_id, paid_from_credit=court_price)
        db.session.add(bk)
        db.session.commit()
        bk_id = bk.id
    sid4 = open_bill(c, 1, card=card_no, minutes=55)
    with app.app_context():
        expect(db.session.get(POSSession, sid4).prepaid_booking_id == bk_id, '[cards] prepaid booking linked to the bill')
    c.post(f'/pos/session/{sid4}/close', data={'payment_method': 'cash'})
    with app.app_context():
        so = db.session.get(POSSession, sid4)
        expect(so.status == 'paid' and (so.play_time_price or 0) == 0 and db.session.get(B, bk_id).status == 'completed',
               '[cards] prepaid hour not charged, booking completed')

    # 10. Counter: Cards page, top-up, sell a card
    expect(c.get(f'/pos/cards?q={card_no}').status_code == 200, '[cards] cards page finds the card')
    b5 = bal()
    c.post(f'/pos/cards/{mem_id}/topup', data={'amount': '25000', 'method': 'cash'})
    expect(abs((bal() - b5) - 25000) < 1, '[cards] top-up at the POS')
    c.post('/pos/cards/sell', data={'name': 'Counter Smoke', 'phone': '07501112233', 'plan_id': '', 'paid_method': 'cash'})
    with app.app_context():
        expect(Member.query.filter_by(phone='07501112233').count() == 1, '[cards] card sold at the POS')

# Rank ladder: Silver -> Gold -> Platinum by money topped up (never down); paying in the online store
# with card credit (card number + PIN, member discount, refund when the order is cancelled).
with app.app_context():
    from app.models.membership import MembershipPlan, Member, CardTransaction
    from app.models.product import Product
    from app.models.order import Order
    from app.services import membership_service as ms
    tiers = {}
    for order_, (name, style, min_dep, pct) in enumerate((('Silver', 'silver', 0, 5), ('Gold', 'gold', 1_000_000, 10),
                                                          ('Platinum', 'platinum', 4_000_000, 15)), start=1):
        p = MembershipPlan.query.filter_by(name=name).first() or MembershipPlan(name=name, price=0, style=style)
        p.min_deposit, p.court_discount, p.lounge_discount, p.is_active, p.sort_order = min_dep, pct, pct, True, order_
        db.session.add(p)
        tiers[name] = p
    db.session.commit()
    silver_id, gold_id, plat_id = tiers['Silver'].id, tiers['Gold'].id, tiers['Platinum'].id
    rk = ms.sell_card('Rank Smoke', '07507770001', plan=tiers['Silver'], pin='4321')
    rk_id, rk_card = rk.id, rk.card_number
    ms.top_up(rk, 900_000, 'cash')
    expect(rk.plan_id == silver_id, '[rank] 900,000 IQD in top-ups stays Silver')
    ms.adjust(rk, 500_000, 'smoke correction')
    ms.apply_rank(rk, commit=True)
    expect(rk.plan_id == silver_id, '[rank] corrections and bonus credit do not count towards a rank')
    ms.top_up(rk, 100_000, 'cash')
    expect(rk.plan_id == gold_id and ms.deposited(rk) == 1_000_000, '[rank] 1,000,000 IQD in top-ups moves up to Gold')
    expect(rk.card_number == rk_card and rk.transactions.filter_by(kind='rank').count() == 1,
           '[rank] same card number after moving up, one rank row in the activity')
    expect(ms.rank_info(rk)['next'] == 'Platinum' and ms.rank_info(rk)['remaining'] == 3_000_000,
           '[rank] progress shows 3,000,000 IQD to Platinum')
    ms.top_up(rk, 3_000_000, 'cash')
    expect(rk.plan_id == plat_id, '[rank] 4,000,000 IQD in top-ups moves up to Platinum')
    tiers['Platinum'].min_deposit = 9_000_000
    db.session.commit()
    ms.apply_rank_all()
    expect(db.session.get(Member, rk_id).plan_id == plat_id, '[rank] raising an amount never moves anyone down')
    tiers['Platinum'].min_deposit = 4_000_000
    db.session.commit()
    off = ms.sell_card('Rank Off', '07507770002', plan=tiers['Silver'], pin='1111')
    off.status = 'frozen'
    db.session.commit()
    try:
        ms.top_up(off, 50_000, 'cash')
        expect(False, '[rank] a deactivated card cannot be topped up')
    except ms.CardError:
        expect(True, '[rank] a deactivated card cannot be topped up')
    nopin = ms.sell_card('Rank NoPin', '07507770003', plan=tiers['Silver'], topup=100_000)
    nopin_card = nopin.card_number
    s = Settings.query.first()
    s.module_store = s.module_members = True
    shop_item = Product(name_ku='Grip', name_en='Smoke grip', price=20_000, stock=10, is_active=True, show_in_website=True)
    db.session.add(shop_item)
    db.session.commit()
    grip_id = shop_item.id


def rank_bal():
    with app.app_context():
        return float(db.session.get(Member, rk_id).balance)


with app.test_client() as shop:
    def card_order(card, pin, qty=2):
        with shop.session_transaction() as sess:
            sess['cart'] = [{'product_id': grip_id, 'quantity': qty}]
        return shop.post('/store/place-order', data={'customer_name': 'Rank Smoke', 'customer_phone': '07507770001',
                                                     'delivery_method': 'pickup', 'payment': 'card',
                                                     'card_number': card, 'card_pin': pin})
    with shop.session_transaction() as sess:
        sess['cart'] = [{'product_id': grip_id, 'quantity': 2}]
    expect('name="card_pin"' in shop.get('/store/checkout').get_data(as_text=True), '[store card] checkout offers paying by card')
    b0 = rank_bal()
    card_order(rk_card, '0000')
    with app.app_context():
        expect(rank_bal() == b0 and not Order.query.filter_by(member_id=rk_id).first(), '[store card] wrong PIN: no order, no charge')
    card_order(nopin_card, '')
    with app.app_context():
        expect(not Order.query.filter_by(customer_phone='07507770001', payment_method='card_credit').first(),
               '[store card] a card without a PIN cannot pay online')
    r = card_order(rk_card, '4321')
    with app.app_context():
        o = Order.query.filter_by(member_id=rk_id).first()
        want = 40_000 - 6_000   # 2 x 20,000 less the Platinum 15% member discount
        expect(o is not None and o.payment_method == 'card_credit' and abs(o.total_price - want) < 1
               and abs((b0 - rank_bal()) - want) < 1, f'[store card] paid {o.total_price if o else None} (want {want}) from credit')
        expect(Product.query.get(grip_id).stock == 8, '[store card] stock taken')
        order_id = o.id
    with app.app_context():
        poor = ms.sell_card('Rank Poor', '07507770004', plan=db.session.get(MembershipPlan, silver_id), topup=1_000, pin='2222')
        poor_card = poor.card_number
    card_order(poor_card, '2222')
    with app.app_context():
        expect(not Order.query.filter_by(customer_phone='07507770001', member_id=Member.query.filter_by(card_number=poor_card).first().id).first(),
               '[store card] not enough credit: refused')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    b1 = rank_bal()
    c.post(f'/admin/api/order/{order_id}/status', json={'status': 'cancelled'})
    expect(abs((rank_bal() - b1) - 34_000) < 1, '[store card] cancelling the order puts the credit back')
    r = c.post(f'/admin/api/order/{order_id}/status', json={'status': 'confirmed'})
    expect(r.status_code == 400 and abs(rank_bal() - b1 - 34_000) < 1, '[store card] a refunded order cannot be re-opened for free')
    expect(c.get('/admin/card-types').status_code == 200 and c.get(f'/admin/members/{rk_id}').status_code == 200,
           '[rank] admin card types and member pages load')
    expect('Platinum' in c.get('/membership').get_data(as_text=True), '[rank] website membership page lists the ranks')

# Card requests: a visitor asks on the website, staff accept (card created and active) or decline
with app.test_client() as guest:
    from app.models.membership import CardRequest
    page = guest.get('/membership').get_data(as_text=True)
    expect('id="cardRequest"' in page, '[card request] website shows the request form')
    guest.post('/membership/request', data={'name': 'Request Smoke', 'phone': '0750 777 0099', 'note': 'evenings'})
    guest.post('/membership/request', data={'name': 'Request Smoke', 'phone': '07507770099'})
    guest.post('/membership/request', data={'name': 'Bot', 'phone': '07507770098', 'website': 'spam'})
    guest.post('/membership/request', data={'name': '', 'phone': '123'})
    with app.app_context():
        reqs = CardRequest.query.filter(CardRequest.name.in_(['Request Smoke', 'Bot', ''])).all()
        expect(len(reqs) == 1 and reqs[0].status == 'pending', f'[card request] one waiting request saved (got {len(reqs)})')
        req_id = reqs[0].id
    guest.post('/membership/request', data={'name': 'Decline Smoke', 'phone': '07507770097'})
    with app.app_context():
        decl_id = CardRequest.query.filter_by(name='Decline Smoke').first().id
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    body = c.get('/admin/members/requests').get_data(as_text=True)
    expect('Request Smoke' in body and 'cardRequestsBadge' in body, '[card request] admin list and menu badge')
    r = c.post(f'/admin/members/requests/{req_id}/accept', data={'plan_id': str(silver_id), 'pin': '5678'})
    with app.app_context():
        rq = db.session.get(CardRequest, req_id)
        m = rq.member
        expect(rq.status == 'accepted' and m is not None and m.status == 'active' and m.plan_id == silver_id
               and m.card_number.startswith('ALP-M-') and m.check_pin('5678'),
               '[card request] accept creates an active Silver card with an ID and PIN')
        expect(r.status_code == 302 and f'/admin/members/{m.id}' in r.headers.get('Location', ''),
               '[card request] accept opens the new member to send the link')
    c.post(f'/admin/members/requests/{req_id}/accept', data={'plan_id': str(silver_id)})
    with app.app_context():
        expect(Member.query.filter_by(name='Request Smoke').count() == 1, '[card request] accepting twice makes no second card')
    c.post(f'/admin/members/requests/{decl_id}/decline')
    with app.app_context():
        expect(db.session.get(CardRequest, decl_id).status == 'declined'
               and not Member.query.filter_by(name='Decline Smoke').first(), '[card request] decline makes no card')
    expect(c.get('/admin/members/requests?status=accepted').status_code == 200
           and c.get('/admin/members/requests?status=declined').status_code == 200, '[card request] history tabs load')

# Rank perks: booking window, monthly free hours and credit (once a month, never revenue, never rank)
with app.app_context():
    from app.models.membership import LoyaltyReward
    plat = db.session.get(MembershipPlan, plat_id)
    plat.book_ahead_days, plat.monthly_free_hours, plat.monthly_credit = 30, 1, 5_000
    plat.perks = 'Free racket rental\nPriority on the waitlist'
    db.session.get(MembershipPlan, silver_id).book_ahead_days = 0
    db.session.commit()
    rk = db.session.get(Member, rk_id)
    rk_token = rk.token
    expect(ms.last_book_day(rk) == date.today() + timedelta(days=29), '[perks] Platinum books 30 days ahead')
    silver_m = Member.query.filter_by(name='Request Smoke').first()
    expect(ms.last_book_day(silver_m) == date.today() + timedelta(days=13), '[perks] Silver books 14 days ahead, like the website')
    try:
        ms.book_with_card(rk, db.session.get(Stadium, 1), date.today() + timedelta(days=31), 18, 1, pin='4321')
        expect(False, '[perks] booking past the window is refused')
    except ms.CardError as exc:
        db.session.rollback()
        expect('days ahead' in str(exc), '[perks] booking past the window is refused')
    rk = db.session.get(Member, rk_id)
    dep0, bal0 = ms.deposited(rk), float(rk.balance)
    hours0 = LoyaltyReward.query.filter_by(member_id=rk_id, kind='court_hour').count()
    perks0 = rk.transactions.filter_by(kind='perk').count()
    rk.perk_month = None
    db.session.commit()
    got = ms.grant_monthly_perks(rk)
    again = ms.grant_monthly_perks(db.session.get(Member, rk_id))
    rk = db.session.get(Member, rk_id)
    perk_tx = rk.transactions.filter_by(kind='perk').all()[:len(rk.transactions.filter_by(kind='perk').all()) - perks0]
    expect(got == (1, 5_000) and again == (0, 0), f'[perks] monthly perks given once a month (got {got}, then {again})')
    expect(abs(float(rk.balance) - bal0 - 5_000) < 1 and len(perk_tx) == 1 and not perk_tx[0].money_in
           and ms.deposited(rk) == dep0, '[perks] monthly credit is free: no revenue, no rank')
    expect(LoyaltyReward.query.filter_by(member_id=rk_id, kind='court_hour').count() - hours0 == 1,
           '[perks] free court hour added')
    next_month = (date.today().replace(day=1) + timedelta(days=32)).replace(day=1)
    expect(ms.grant_monthly_perks(rk, today=next_month) == (1, 5_000), '[perks] given again next month')
    expect(ms.grant_monthly_perks(db.session.get(Member, Member.query.filter_by(name='Rank Off').first().id)) == (0, 0),
           '[perks] a deactivated card gets no perks')
    # Inactive: a card last used 70 days ago shows at 60 days; a fresh card does not
    old = ms.sell_card('Inactive Smoke', '07507770055', plan=db.session.get(MembershipPlan, silver_id))
    long_ago = datetime.now() - timedelta(days=70)
    old.created_at = long_ago
    for tx in old.transactions.all():
        tx.created_at = long_ago
    db.session.commit()
    old_id = old.id
    ids60 = [r['member'].id for r in ms.inactive_members(60)]
    expect(old_id in ids60 and rk_id not in ids60, '[inactive] 70 days away shows at 60 days, active members do not')
    expect(old_id not in [r['member'].id for r in ms.inactive_members(90)], '[inactive] not in the 90-day list')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    body = c.get('/admin/members/inactive?days=60').get_data(as_text=True)
    expect('Inactive Smoke' in body and 'wa.me/9647507770055' in body, '[inactive] list with a WhatsApp win-back link')
    c.post('/admin/members/inactive/message', data={'winback_message': 'Hey {name}, card {card}: {link}', 'days': '60'})
    body = c.get('/admin/members/inactive?days=60&all=1').get_data(as_text=True)
    expect('Hey%20Inactive' in body, '[inactive] the edited message is used')
    c.post(f'/admin/members/{old_id}/contacted')
    expect('Inactive Smoke' not in c.get('/admin/members/inactive?days=60').get_data(as_text=True),
           '[inactive] messaged members are hidden for 14 days')
    expect('racket rental' in c.get('/admin/card-types').get_data(as_text=True), '[perks] card types show the perks')

# Wallet passes: hidden until configured; then a signed Apple pass and a signed Google link
with app.test_client() as guest:
    page = guest.get(f'/card/{rk_token}').get_data(as_text=True)
    expect('wallet/apple' not in page and guest.get(f'/card/{rk_token}/wallet/apple').status_code == 404
           and guest.get(f'/card/{rk_token}/wallet/google').status_code == 404, '[wallet] off until set up')
    expect('Priority on the waitlist' in page and '30' in page, '[perks] member sees their perks on the card page')
    import json as _json, zipfile as _zip, hashlib as _hash, io as _io
    from cryptography import x509 as _x509
    from cryptography.x509.oid import NameOID as _Oid
    from cryptography.hazmat.primitives import hashes as _h, serialization as _ser
    from cryptography.hazmat.primitives.asymmetric import rsa as _rsa, padding as _pad
    from cryptography.hazmat.primitives.serialization import pkcs7 as _pkcs7
    wdir = tempfile.mkdtemp()
    key = _rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = _x509.Name([_x509.NameAttribute(_Oid.COMMON_NAME, 'Smoke Pass')])
    cert = (_x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(datetime(2020, 1, 1)).not_valid_after(datetime(2040, 1, 1))
            .sign(key, _h.SHA256()))
    pem_cert = cert.public_bytes(_ser.Encoding.PEM)
    pem_key = key.private_bytes(_ser.Encoding.PEM, _ser.PrivateFormat.PKCS8, _ser.NoEncryption())
    for fn, data in (('cert.pem', pem_cert), ('key.pem', pem_key), ('wwdr.pem', pem_cert)):
        open(os.path.join(wdir, fn), 'wb').write(data)
    open(os.path.join(wdir, 'g.json'), 'w').write(_json.dumps({'client_email': 'smoke@example.iam',
                                                              'private_key': pem_key.decode()}))
    wallet_env = {'APPLE_PASS_TYPE_ID': 'pass.smoke', 'APPLE_TEAM_ID': 'TEAM123456',
                  'APPLE_PASS_CERT': os.path.join(wdir, 'cert.pem'), 'APPLE_PASS_KEY': os.path.join(wdir, 'key.pem'),
                  'APPLE_WWDR_CERT': os.path.join(wdir, 'wwdr.pem'), 'GOOGLE_WALLET_ISSUER_ID': '3388000000099',
                  'GOOGLE_WALLET_KEY_FILE': os.path.join(wdir, 'g.json')}
    os.environ.update(wallet_env)
    try:
        expect('wallet/apple' in guest.get(f'/card/{rk_token}').get_data(as_text=True), '[wallet] buttons show once set up')
        r = guest.get(f'/card/{rk_token}/wallet/apple')
        z = _zip.ZipFile(_io.BytesIO(r.data))
        names = set(z.namelist())
        manifest = _json.loads(z.read('manifest.json'))
        pj = _json.loads(z.read('pass.json'))
        expect(r.status_code == 200 and r.mimetype == 'application/vnd.apple.pkpass'
               and {'pass.json', 'icon.png', 'logo.png', 'manifest.json', 'signature'} <= names,
               '[wallet] Apple pass has the required files')
        expect(all(_hash.sha1(z.read(n)).hexdigest() == h for n, h in manifest.items())
               and set(manifest) == names - {'manifest.json', 'signature'}, '[wallet] Apple manifest hashes match')
        expect(len(_pkcs7.load_der_pkcs7_certificates(z.read('signature'))) >= 1, '[wallet] Apple signature is a PKCS#7 file')
        expect(pj['barcodes'][0]['message'] == rk_card and pj['barcodes'][0]['format'] == 'PKBarcodeFormatCode128'
               and pj['serialNumber'] == rk_card, '[wallet] Apple pass barcode is the Card ID (Code 128)')
        r = guest.get(f'/card/{rk_token}/wallet/google')
        loc = r.headers.get('Location', '')
        jwt = loc.rsplit('/', 1)[-1]
        head, body_, sig = jwt.split('.')

        def _unb64(s):
            import base64
            return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))
        ok_sig = True
        try:
            key.public_key().verify(_unb64(sig), f'{head}.{body_}'.encode(), _pad.PKCS1v15(), _h.SHA256())
        except Exception:
            ok_sig = False
        claims = _json.loads(_unb64(body_))
        obj = claims['payload']['genericObjects'][0]
        expect(r.status_code == 302 and loc.startswith('https://pay.google.com/gp/v/save/') and ok_sig,
               '[wallet] Google link is a signed JWT')
        expect(obj['barcode']['value'] == rk_card and obj['barcode']['type'] == 'CODE_128'
               and claims['typ'] == 'savetowallet', '[wallet] Google pass barcode is the Card ID (Code 128)')
        expect('nfc' not in pj and 'smartTapRedemptionValue' not in obj and 'phone near the reader' not in
               guest.get(f'/card/{rk_token}').get_data(as_text=True), '[phone tap] off until set up')
        from app.services import wallet as _wallet
        print(_wallet.make_tap_keys(wdir))
        os.environ['APPLE_NFC_PUBLIC_KEY'] = os.path.join(wdir, 'tap-public-key.pem')
        os.environ['GOOGLE_WALLET_SMART_TAP'] = '1'
        wallet_env.update({'APPLE_NFC_PUBLIC_KEY': '', 'GOOGLE_WALLET_SMART_TAP': ''})
        pj = _json.loads(_zip.ZipFile(_io.BytesIO(guest.get(f'/card/{rk_token}/wallet/apple').data)).read('pass.json'))
        import base64 as _b64
        tap_key = _ser.load_der_public_key(_b64.b64decode(pj['nfc']['encryptionPublicKey']))
        expect(pj['nfc']['message'] == rk_card and tap_key.curve.name == 'secp256r1',
               '[phone tap] Apple pass sends the Card ID to the reader (P-256 key)')
        loc = guest.get(f'/card/{rk_token}/wallet/google').headers.get('Location', '')
        g = _json.loads(_unb64(loc.rsplit('/', 1)[-1].split('.')[1]))['payload']
        expect(g['genericObjects'][0].get('smartTapRedemptionValue') == rk_card and g['genericClasses'][0].get('enableSmartTap'),
               '[phone tap] Google pass has Smart Tap with the Card ID')
        expect('phone near the reader' in guest.get(f'/card/{rk_token}').get_data(as_text=True),
               '[phone tap] card page tells members to tap their phone')
        expect('already exist' in _wallet.make_tap_keys(wdir), '[phone tap] keys are never overwritten')
    finally:
        for k in wallet_env:
            os.environ.pop(k, None)
        shutil.rmtree(wdir, ignore_errors=True)

# NFC tags, booking on the website with card credit, and card refunds
with app.app_context():
    from app.utils.hours import venue_hours
    st_ = Settings.query.first()
    st_.module_members, st_.member_online_booking = True, True
    db.session.commit()
    payer = ms.sell_card('Pay Smoke', '07507770066', plan=db.session.get(MembershipPlan, silver_id), topup=200_000, pin='2468')
    payer_id, payer_card = payer.id, payer.card_number
    ms.link_nfc(payer, '04:A2:1B:7C')
    expect(ms.find_member('04A21B7C') and ms.find_member('04A21B7C').id == payer_id, '[nfc] a tapped tag finds the card')
    try:
        ms.link_nfc(db.session.get(Member, rk_id), '04a21b7c')
        expect(False, '[nfc] one tag cannot be on two cards')
    except ms.CardError:
        db.session.rollback()
        expect(True, '[nfc] one tag cannot be on two cards')
    book_hour = venue_hours(st_)[-3]
    book_day = (date.today() + timedelta(days=5)).isoformat()
    court2_price = float(db.session.get(Stadium, 2).price_per_hour or st_.price_per_hour or 40000)


def payer_bal():
    with app.app_context():
        return float(db.session.get(Member, payer_id).balance)


with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    r = c.get('/pos/members/api/lookup?q=04A21B7C')
    expect(r.status_code == 200 and (r.get_json() or {}).get('member', {}).get('card_number') == payer_card,
           '[nfc] tapping the tag at the counter finds the card')
    expect('nfc-uid' not in c.get(f'/admin/members/{payer_id}').get_data(as_text=True), '[nfc] member page shows the linked tag')

with app.test_client() as guest:
    expect('name="payment" value="card"' in guest.get('/booking/').get_data(as_text=True), '[book credit] booking page offers card credit')
    body = {'stadium_id': 2, 'date': book_day, 'start_hour': book_hour, 'duration_hours': 1,
            'customer_name': 'Pay Smoke', 'customer_phone': '07507770066', 'payment': 'card', 'card_number': payer_card}
    b0 = payer_bal()
    r = guest.post('/booking/api/create-booking', json=dict(body, card_pin='0000'))
    expect(r.status_code == 400 and payer_bal() == b0, '[book credit] wrong PIN: no booking, no charge')
    r = guest.post('/booking/api/create-booking', json=dict(body, card_pin='2468'))
    d = r.get_json() or {}
    with app.app_context():
        bk = db.session.get(Booking, d.get('booking_id') or 0)
        want = int(court2_price - round(court2_price * 5 / 100))   # Silver 5% off courts
        ok = bk is not None and bk.status == 'confirmed' and bk.member_id == payer_id
        expect(r.status_code == 201 and ok and abs((b0 - payer_bal()) - bk.final_price) < 1 and bk.paid_from_credit == bk.final_price,
               f'[book credit] booked and paid from credit ({b0 - payer_bal():.0f} taken, booking {bk.final_price if bk else None})')
        book_id, book_paid = bk.id, float(bk.final_price)
    conf = guest.get(d['confirmation_url']).get_data(as_text=True)
    expect('card credit' in conf, '[book credit] confirmation says it was paid with the card')
    r = guest.post('/booking/api/create-booking', json=dict(body, card_pin='2468'))
    expect(r.status_code == 409, '[book credit] the same slot cannot be booked twice')
    poor_body = dict(body, card_number=poor_card, card_pin='2222', date=(date.today() + timedelta(days=6)).isoformat())
    expect(guest.post('/booking/api/create-booking', json=poor_body).status_code == 400, '[book credit] not enough credit is refused')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    with app.app_context():
        spend_tx = CardTransaction.query.filter_by(member_id=payer_id, kind='spend', booking_id=book_id).first()
        spend_id = spend_tx.id
        expect(ms.refundable(spend_tx) == book_paid, '[refund] the whole booking charge can be refunded')
    b1 = payer_bal()
    c.post(f'/admin/members/{payer_id}/refund/{spend_id}', data={'amount': '10000', 'reason': 'late start'})
    expect(abs(payer_bal() - b1 - 10_000) < 1, '[refund] part of a charge goes back to the card')
    c.post(f'/admin/members/{payer_id}/refund/{spend_id}', data={'amount': str(int(book_paid)), 'reason': 'too much'})
    expect(abs(payer_bal() - b1 - 10_000) < 1, '[refund] cannot refund more than is left of the charge')
    c.post(f'/admin/api/booking/{book_id}/status', json={'status': 'cancelled'})
    expect(abs(payer_bal() - b1 - book_paid) < 1, '[refund] cancelling the booking gives back only the rest')
    with app.app_context():
        expect(ms.refundable(db.session.get(CardTransaction, spend_id)) == 0, '[refund] nothing left to refund after that')
    b2 = payer_bal()
    c.post(f'/admin/members/{payer_id}/payout', data={'amount': '50000', 'method': 'cash', 'note': 'leaving Duhok'})
    with app.app_context():
        po = CardTransaction.query.filter_by(member_id=payer_id, kind='payout').first()
        expect(abs(b2 - payer_bal() - 50_000) < 1 and po and po.money_in == -50_000,
               '[refund] credit paid back in cash comes off the card and the money taken')
    c.post(f'/admin/members/{payer_id}/payout', data={'amount': '99999999', 'method': 'cash', 'note': 'x'})
    expect(abs(b2 - payer_bal() - 50_000) < 1, '[refund] cannot pay back more than the balance')
    # a store order refunded by hand in part, then cancelled: only the rest goes back
    with app.app_context():
        grip = db.session.get(Product, grip_id)
        grip.stock = 10
        db.session.commit()
with app.test_client() as shop:
    with shop.session_transaction() as sess:
        sess['cart'] = [{'product_id': grip_id, 'quantity': 1}]
    shop.post('/store/place-order', data={'customer_name': 'Pay Smoke', 'customer_phone': '07507770066',
                                          'delivery_method': 'pickup', 'payment': 'card', 'card_number': payer_card,
                                          'card_pin': '2468'})
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    with app.app_context():
        so = Order.query.filter_by(member_id=payer_id).first()
        so_id, so_total = so.id, float(so.total_price)
        so_tx = CardTransaction.query.filter_by(order_id=so_id, kind='spend').first()
        expect(so_tx is not None, '[refund] store charge is linked to its order')
    b3 = payer_bal()
    c.post(f'/admin/members/{payer_id}/refund/{so_tx.id}', data={'amount': '5000', 'reason': 'scratched'})
    c.post(f'/admin/api/order/{so_id}/status', json={'status': 'cancelled'})
    expect(abs(payer_bal() - b3 - so_total) < 1, '[refund] partial refund + order cancel = the order total, not more')

# Website extras: happy-hour countdown, weather line, sound button
with app.app_context():
    from app.models.site_content import SiteOption
    from app.models.category import Category
    from app.models.open_game import OpenGame, OpenGamePlayer
    from app.services import site_extras, game_service, site_content
    venue_now = site_extras.now()
    st_ = Settings.query.first()
    st_.discount_percentage, st_.discount_start_hour, st_.discount_end_hour = 20, venue_now.hour, (venue_now.hour + 2) % 24
    db.session.commit()


def set_opt(key, value):
    with app.app_context():
        row = db.session.get(SiteOption, key) or SiteOption(key=key)
        row.value = value
        db.session.add(row)
        db.session.commit()


with app.test_client() as guest:
    home = guest.get('/').get_data(as_text=True)
    expect('data-ws-countdown' in home and 'Happy hour: 20% off courts' in home, '[extras] countdown shows during quiet hours')
    expect('data-ws-countdown' in guest.get('/booking/').get_data(as_text=True), '[extras] countdown on the booking page too')
    with app.app_context():
        st_ = Settings.query.first()
        st_.discount_start_hour, st_.discount_end_hour = (venue_now.hour + 3) % 24, (venue_now.hour + 4) % 24
        db.session.commit()
    expect('data-ws-countdown' not in guest.get('/').get_data(as_text=True), '[extras] no countdown outside quiet hours')
    with app.app_context():
        hh = site_extras.happy_hour(Settings.query.first(), at=venue_now.replace(hour=(venue_now.hour + 3) % 24, minute=30, second=0, microsecond=0))
    expect(hh is not None and hh['seconds_left'] == 1800 and hh['pct'] == 20, '[extras] countdown counts to the end of quiet hours')
    site_extras._WX['test'] = {'temp': 41, 'code': 0}
    expect('41°C in Duhok. Too hot outside?' in guest.get('/').get_data(as_text=True), '[extras] hot weather line')
    site_extras._WX['test'] = {'temp': 12, 'code': 61}
    expect('our indoor courts stay dry' in guest.get('/').get_data(as_text=True).lower(), '[extras] rain weather line')
    site_extras._WX['test'] = {'temp': 9, 'code': 3}
    expect('9°C and cloudy in Duhok' in guest.get('/').get_data(as_text=True), '[extras] cloudy weather line (the line always shows)')
    site_extras._WX['test'] = {'temp': 14, 'code': 45}
    expect('foggy in Duhok' in guest.get('/').get_data(as_text=True), '[extras] fog weather line')
    set_opt('x_weather_on', '0')
    expect('ws-pill--wx' not in guest.get('/').get_data(as_text=True), '[extras] weather line can be switched off')
    set_opt('x_weather_on', '1')
    site_extras._WX['test'] = None
    expect('ws-pill--wx' not in guest.get('/').get_data(as_text=True), '[extras] no weather, no line')
    home = guest.get('/').get_data(as_text=True)
    expect('data-ws-sound-on' in home and 'ws-soundbtn' not in home, '[extras] hover sound always on, no speaker button')
    set_opt('x_sound_on', '0')
    expect('data-ws-sound-on' not in guest.get('/').get_data(as_text=True), '[extras] hover sound can be switched off in the admin')
    set_opt('x_sound_on', '1')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    check(c, '/admin/website?tab=extras', label='[extras] ')
    r = c.post('/admin/website/extras', data={k: '1' for k in site_extras.FLAGS if k != 'x_happy_on'} | {
        'x_wx_hot': '35', 'x_wx_cold': '5'})
    with app.app_context():
        site_content.forget()
        expect(not site_extras.flag('x_happy_on') and site_extras.flag('x_games_on'), '[extras] switches saved in the admin')
    c.post('/admin/website/extras', data={k: '1' for k in site_extras.FLAGS} | {
        'x_wx_hot': '35', 'x_wx_cold': '5'})

# Find me a game
with app.app_context():
    from app.utils.hours import venue_hours
    g_hours = venue_hours(Settings.query.first())
    g_hour = g_hours[3]
    g_day = (venue_now.date() + timedelta(days=8)).isoformat()
    n_courts = Stadium.query.filter_by(is_active=True, show_in_booking=True).count()
with app.test_client() as guest:
    check(guest, '/play', label='[games] ')
    r = guest.post('/play/new', data={'day': g_day, 'hour': g_hour, 'hours': 1, 'level': 2, 'name': 'Host Smoke', 'phone': '07501110001'})
    loc = r.headers.get('Location', '')
    expect(r.status_code == 302 and '/play/me/' in loc, '[games] a game is opened')
    page = guest.get(loc).get_data(as_text=True)
    expect('3 more needed' in page, '[games] status page counts the players still needed')
    listing = guest.get('/play').get_data(as_text=True)
    expect('Host S.' in listing and '07501110001' not in listing, '[games] list shows first names only, never phones')
    with app.app_context():
        game = OpenGame.query.order_by(OpenGame.id.desc()).first()
        g_token, g_id = game.token, game.id
    guest.post(f'/play/{g_token}/join', data={'name': 'Copy Host', 'phone': '0750 111 0001'})
    with app.app_context():
        expect(len(db.session.get(OpenGame, g_id).players) == 1, '[games] the same phone cannot join twice')
    guest.post(f'/play/{g_token}/join', data={'name': 'Bot', 'phone': '07500000009', 'website': 'spam'})
    with app.app_context():
        expect(len(db.session.get(OpenGame, g_id).players) == 1, '[games] honeypot stops bots')
    r2 = guest.post(f'/play/{g_token}/join', data={'name': 'Two Smoke', 'phone': '07501110002'})
    leaver = r2.headers.get('Location', '').rsplit('/', 1)[-1]
    guest.post(f'/play/me/{leaver}/leave')
    with app.app_context():
        expect(len(db.session.get(OpenGame, g_id).players) == 1, '[games] a player can leave an open game')
    for i in (2, 3, 4):
        guest.post(f'/play/{g_token}/join', data={'name': f'Player{i} Smoke', 'phone': f'0750111000{i}'})
    with app.app_context():
        game = db.session.get(OpenGame, g_id)
        bk = db.session.get(Booking, game.booking_id or 0)
        expect(game.status == 'booked' and bk is not None and bk.status == 'pending' and 'Player4 Smoke' in (bk.notes or '')
               and bk.customer_name == 'Host Smoke', '[games] the fourth player books a court (pending, all four in the notes)')
        game_court = bk.stadium_id if bk else None
    r = guest.post(f'/play/{g_token}/join', data={'name': 'Late Smoke', 'phone': '07501110009'})
    with app.app_context():
        expect(len(db.session.get(OpenGame, g_id).players) == 4, '[games] a full game takes no fifth player')
    r = guest.post('/play/new', data={'day': venue_now.date().isoformat(), 'hour': (venue_now.hour - 1) % 24 if (venue_now.hour - 1) % 24 in g_hours else g_hours[0],
                                      'hours': 1, 'level': 2, 'name': 'Past Smoke', 'phone': '07501110020'})
    with app.app_context():
        expect(not OpenGamePlayer.query.filter_by(name='Past Smoke').first() or venue_now.hour < g_hours[0],
               '[games] a time that has passed cannot be opened')
    # every court taken by the time four join: no booking, the club is told
    r = guest.post('/play/new', data={'day': g_day, 'hour': g_hours[4], 'hours': 1, 'level': 1, 'name': 'Full Smoke', 'phone': '07501110030'})
    with app.app_context():
        game2 = OpenGame.query.order_by(OpenGame.id.desc()).first()
        g2_token, g2_id = game2.token, game2.id
        begin = game_service.start_at(game2.day, game2.hour)
        for court in Stadium.query.filter_by(is_active=True, show_in_booking=True).all():
            db.session.add(Booking(stadium_id=court.id, customer_name='Taken', customer_phone='0750', date=begin.date(),
                                   start_time=begin.time(), end_time=(begin + timedelta(hours=1)).time(), duration_hours=1,
                                   final_price=1, status='confirmed'))
        db.session.commit()
    for i in (1, 2, 3):
        guest.post(f'/play/{g2_token}/join', data={'name': f'F{i} Smoke', 'phone': f'0750111004{i}'})
    with app.app_context():
        game2 = db.session.get(OpenGame, g2_id)
        expect(game2.status == 'no_court' and game2.booking_id is None, '[games] no free court: no double booking, marked for a call')
    r = guest.post('/play/new', data={'day': g_day, 'hour': g_hours[4], 'hours': 1, 'level': 1, 'name': 'Again Smoke', 'phone': '07501110050'})
    with app.app_context():
        expect(OpenGamePlayer.query.filter_by(name='Again Smoke').first() is None, '[games] cannot open a game when every court is taken')
        old = OpenGame(day=venue_now.date() - timedelta(days=2), hour=g_hours[0], hours=1, level=2, status='open')
        old.players.append(OpenGamePlayer(name='Old Smoke', phone='07501110060', is_host=True))
        db.session.add(old)
        db.session.commit()
        old_id = old.id
    guest.get('/play')
    with app.app_context():
        expect(db.session.get(OpenGame, old_id).status == 'expired', '[games] games whose time passed expire')
    set_opt('x_games_on', '0')
    expect(guest.get('/play').status_code == 404, '[games] can be switched off')
    set_opt('x_games_on', '1')

# Lounge pre-order with a court booking
with app.app_context():
    cat = Category(name_ku='Lounge', name_en='Lounge', is_active=True, show_on_website=False, show_on_pos=True, preorder=True)
    db.session.add(cat)
    db.session.flush()
    tea = Product(name_ku='Iced tea', name_en='Iced tea', price=3000, stock=5, category_id=cat.id, is_active=True, show_in_pos=True)
    db.session.add(tea)
    db.session.commit()
    tea_id = tea.id
    pre_hour = g_hours[5]
    pre_day = (venue_now.date() + timedelta(days=9)).isoformat()


def tea_stock():
    with app.app_context():
        return db.session.get(Product, tea_id).stock


with app.test_client() as guest:
    expect('Iced tea' in guest.get('/booking/').get_data(as_text=True), '[pre-order] booking page lists lounge items')
    body = {'stadium_id': 1, 'date': pre_day, 'start_hour': pre_hour, 'duration_hours': 1,
            'customer_name': 'Pre Smoke', 'customer_phone': '07507770099'}
    r = guest.post('/booking/api/create-booking', json=dict(body, items=[{'id': grip_id, 'qty': 1}]))
    with app.app_context():
        expect(r.status_code == 400 and not Booking.query.filter_by(customer_name='Pre Smoke').first(),
               '[pre-order] items outside the lounge menu are refused (and nothing is booked)')
    r = guest.post('/booking/api/create-booking', json=dict(body, items=[{'id': tea_id, 'qty': 9}]))
    expect(r.status_code == 400 and 'Only 5 left' in (r.get_json() or {}).get('message', ''), '[pre-order] stock is checked')
    r = guest.post('/booking/api/create-booking', json=dict(body, items=[{'id': tea_id, 'qty': 2}]))
    d = r.get_json() or {}
    with app.app_context():
        o = Order.query.filter_by(booking_id=d.get('booking_id')).first()
        expect(r.status_code == 201 and o is not None and o.total_price == 6000 and o.payment_method is None
               and o.delivery_method == 'pickup', '[pre-order] guest booking saves the lounge order (pay at the lounge)')
        pre_book_id = d.get('booking_id')
    expect(tea_stock() == 3, '[pre-order] stock goes down')
    expect('Iced tea' in guest.get(d['confirmation_url']).get_data(as_text=True), '[pre-order] confirmation lists the order')
    card_body = dict(body, stadium_id=1, date=(venue_now.date() + timedelta(days=10)).isoformat(), customer_name='Pay Smoke',
                     customer_phone='07507770066', payment='card', card_number=payer_card, card_pin='2468', items=[{'id': tea_id, 'qty': 1}])
    pb0 = payer_bal()
    r = guest.post('/booking/api/create-booking', json=card_body)
    d2 = r.get_json() or {}
    with app.app_context():
        bk2 = db.session.get(Booking, d2.get('booking_id') or 0)
        o2 = Order.query.filter_by(booking_id=d2.get('booking_id')).first()
        expect(r.status_code == 201 and o2 is not None and o2.payment_method == 'card_credit'
               and abs((pb0 - payer_bal()) - (bk2.final_price + o2.total_price)) < 1,
               '[pre-order] card booking pays the court and the lounge from the card')
        card_book_id = bk2.id if bk2 else 0
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
    c.post(f'/admin/api/booking/{pre_book_id}/status', json={'status': 'cancelled'})
    with app.app_context():
        expect(Order.query.filter_by(booking_id=pre_book_id).first().status == 'cancelled', '[pre-order] cancelling the booking cancels the order')
    expect(tea_stock() == 4, '[pre-order] stock comes back with the cancel')
    c.post(f'/admin/api/booking/{card_book_id}/status', json={'status': 'cancelled'})
    expect(abs(payer_bal() - pb0) < 1, '[pre-order] cancelling a card booking gives back the court and the lounge')
    check(c, '/admin/categories', label='[pre-order] ')
set_opt('x_preorder_on', '0')
with app.test_client() as guest:
    expect('Iced tea' not in guest.get('/booking/').get_data(as_text=True), '[pre-order] can be switched off')
set_opt('x_preorder_on', '1')

# languages: new pages have no missing texts
for lang in ('ar', 'ku'):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        for url in ('/play', '/', '/booking/'):
            r = check(c, url, label=f'[extras {lang}] ')
            expect(b'ws_game' not in r.data and b'ws_pre_' not in r.data and b'ws_wx' not in r.data,
                   f'[extras {lang}] {url} fully translated')

# Dashboard court board: day / week / month, all courts or one
with app.app_context():
    from app.models.stadium import Stadium as _St
    bd_day = date.today() + timedelta(days=20)
    bd_court = _St.query.filter_by(is_active=True).order_by(_St.sort_order, _St.id).first().id
    db.session.add(Booking(stadium_id=bd_court, customer_name='Board Smoke', customer_phone='0750', date=bd_day,
                           start_time=time(18), end_time=time(20), duration_hours=2, final_price=1, status='pending'))
    db.session.commit()
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    dash = c.get('/admin/dashboard').get_data(as_text=True)
    expect('id="tlViews"' in dash and 'data-view="month"' in dash and 'data-court="all"' in dash, '[board] dashboard has the view tabs and court buttons')
    d = c.get(f'/admin/api/board?view=day&date={bd_day.isoformat()}').get_json()
    blk = [b for b in d['days'][0]['blocks'][str(bd_court)] if b['name'] == 'Board Smoke'] if d else []
    expect(d and d['view'] == 'day' and len(d['days']) == 1 and blk and blk[0]['span'] == 2, '[board] day view')
    d = c.get(f'/admin/api/board?view=week&date={bd_day.isoformat()}').get_json()
    first = date.fromisoformat(d['days'][0]['date'])
    expect(len(d['days']) == 7 and first.weekday() == 5 and first <= bd_day <= first + timedelta(days=6), '[board] week view runs Saturday to Friday')
    wk_day = next(x for x in d['days'] if x['date'] == bd_day.isoformat())
    expect(any(b['name'] == 'Board Smoke' for b in wk_day['blocks'][str(bd_court)]), '[board] the booking shows on its day in the week')
    d = c.get(f'/admin/api/board?view=month&date={bd_day.isoformat()}').get_json()
    mday = next(x for x in d['days'] if x['date'] == bd_day.isoformat())
    expect(d['days'][0]['day'] == 1 and len(d['weekdays']) == 7 and mday['stats'][str(bd_court)]['booked'] >= 2
           and mday['stats'][str(bd_court)]['pending'] >= 1 and d['month_name'], '[board] month view counts booked hours and pending bookings')
    expect(c.get('/admin/api/board?view=nonsense&date=bad').get_json()['view'] == 'day', '[board] bad input falls back to today')
for lang, word in (('ar', 'أسبوع'), ('ku', 'حەفتی')):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
        page = c.get('/admin/dashboard').get_data(as_text=True)
        d = c.get(f'/admin/api/board?view=month&date={bd_day.isoformat()}').get_json()
        expect(word in page and 'board_' not in page and not d['month_name'].startswith('month_'), f'[board {lang}] translated')
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(staff_id)
    r = c.get('/admin/api/board?view=week')
    expect(r.status_code in (302, 401, 403), '[board] staff without dashboard access cannot read it')

# UI touches: script in place, no language flip or numbers strip
with app.test_client() as c:
    home = c.get('/').get_data(as_text=True)
    js = c.get('/static/js/site.js').get_data(as_text=True)
    expect(all(k in js for k in ('ws-ballbar', 'ws-courtline', 'ws-flip-h', 'ws-magnet', 'ws-shine')), '[ui] site script has the touches')
    expect('ws-flip-out' not in js and "getItem('ws-flip')" not in home and 'ws-numbers' not in home, '[ui] language flip and numbers strip are gone')

from app.utils import rate_limit as _rl0
_rl0._hits.clear()

# Live court status, week calendar, rebook next week
with app.app_context():
    from app.models.court_block import CourtBlock
    from app.utils.hours import venue_hours
    from app.services.slots import slot_start
    st_ = Settings.query.first()
    lv_hours = venue_hours(st_)
    lv_day = venue_now.date() + timedelta(days=12)
    lv_hour = lv_hours[2]
    lv_courts = [c.id for c in Stadium.query.filter_by(is_active=True, show_in_booking=True).all()]
    at = slot_start(lv_day, lv_hour, st_)
    live = site_extras.courts_now(st_, at=at)
    expect(live == {'state': 'free', 'free': len(lv_courts), 'total': len(lv_courts)}, f'[live] all courts free ({live})')
    db.session.add(Booking(stadium_id=lv_courts[0], customer_name='Live One', customer_phone='0750', date=at.date(), start_time=at.time(),
                           end_time=(at + timedelta(hours=1)).time(), duration_hours=1, final_price=1, status='pending'))
    db.session.commit()
    live = site_extras.courts_now(st_, at=at)
    expect(live['state'] == 'free' and live['free'] == len(lv_courts) - 1, '[live] a pending booking counts as taken')
    for cid in lv_courts[1:]:
        db.session.add(Booking(stadium_id=cid, customer_name='Live All', customer_phone='0750', date=at.date(), start_time=at.time(),
                               end_time=(at + timedelta(hours=2)).time(), duration_hours=2, final_price=1, status='confirmed'))
    db.session.commit()
    live = site_extras.courts_now(st_, at=at)
    expect(live == {'state': 'full', 'next': lv_hours[3]}, f'[live] all taken: shows the next free hour ({live})')
    closed_hour = next((h for h in range(24) if h not in lv_hours), None)
    if closed_hour is not None:
        live = site_extras.courts_now(st_, at=datetime.combine(lv_day, time(hour=closed_hour)))
        expect(live['state'] == 'closed' and live['opens'] in lv_hours, f'[live] closed hours say when it opens ({live})')
    lv_block = CourtBlock(stadium_id=lv_courts[0], start_at=at + timedelta(hours=4), end_at=at + timedelta(hours=5), reason='smoke')
    db.session.add(lv_block)
    db.session.commit()
    live = site_extras.courts_now(st_, at=at + timedelta(hours=4))
    expect(live['state'] == 'free' and live['free'] == len(lv_courts) - 1, '[live] a closed court is not free')
with app.test_client() as guest:
    r = guest.get('/api/live-courts')
    expect(r.status_code == 200 and r.headers.get('Cache-Control') == 'no-store', '[live] refresh endpoint')
    set_opt('x_live_on', '0')
    expect('ws-pill--live' not in guest.get('/').get_data(as_text=True), '[live] can be switched off')
    set_opt('x_live_on', '1')

    # week calendar
    wk = guest.get('/booking/week').get_data(as_text=True)
    expect('The week at a glance' in wk and 'hour=' in wk, '[week] calendar page links free hours to the booking page')
    nxt = guest.get('/booking/week?next=1').get_data(as_text=True)
    with app.app_context():
        from app.routes.booking import week_grid
        grid = week_grid(Settings.query.first(), venue_now.replace(tzinfo=None), 7)
        cell = grid['cells'].get((lv_day, lv_hour)) if lv_day in grid['days'] else None
    expect(cell is not None and cell['free'] == 0, f'[week] a full hour shows as full ({cell})')
    expect(cell is None or 'ws_week' not in nxt, '[week] next week page renders')
    expect('"hour": 20' in guest.get('/booking/?court=1&date=' + lv_day.isoformat() + '&hour=20').get_data(as_text=True),
           '[week] booking page takes the hour from the calendar')
    set_opt('x_week_on', '0')
    expect(guest.get('/booking/week').status_code == 404 and 'See the whole week' not in guest.get('/booking/').get_data(as_text=True),
           '[week] can be switched off')
    set_opt('x_week_on', '1')

    # rebook: same time next week
    import html as _html, json as _json
    rb_day = venue_now.date() + timedelta(days=2)
    rb_hour = lv_hours[-3]
    r = guest.post('/booking/api/create-booking', json={'stadium_id': lv_courts[0], 'date': rb_day.isoformat(), 'start_hour': rb_hour,
                                                        'duration_hours': 1, 'customer_name': 'Again Smoke', 'customer_phone': '07501119988'})
    d = r.get_json() or {}
    conf = guest.get(d.get('confirmation_url', '/x')).get_data(as_text=True)
    m = re.search(r"data-body='([^']*)'", conf)
    body = _json.loads(_html.unescape(m.group(1))) if m else {}
    expect('Same time next week?' in conf and body.get('date') == (rb_day + timedelta(days=7)).isoformat()
           and body.get('start_hour') == rb_hour and body.get('stadium_id') == lv_courts[0], f'[rebook] offers the same slot next week ({body})')
    with app.app_context():
        nb = slot_start(rb_day + timedelta(days=7), rb_hour, Settings.query.first())
        db.session.add(Booking(stadium_id=lv_courts[0], customer_name='Taken', customer_phone='0750', date=nb.date(), start_time=nb.time(),
                               end_time=(nb + timedelta(hours=1)).time(), duration_hours=1, final_price=1, status='confirmed'))
        db.session.commit()
    conf = guest.get(d['confirmation_url']).get_data(as_text=True)
    m = re.search(r"data-body='([^']*)'", conf)
    body = _json.loads(_html.unescape(m.group(1))) if m else {}
    expect(len(lv_courts) > 1 and body.get('stadium_id') not in (None, lv_courts[0]) and 'is taken then' in conf,
           '[rebook] same court taken next week: offers another court')
    expect('data-ws-stub' in conf and 'data-ws-save' in conf and 'Court ticket' in conf and 'Save to phone' in conf,
           '[ui] confirmation is a ticket with a tear-off stub and Save to phone')
    r = guest.post('/booking/api/create-booking', json=body)
    expect(r.status_code == 201, '[rebook] one tap books it')
    with app.app_context():
        for cid in lv_courts:
            if not Booking.query.filter(Booking.stadium_id == cid, Booking.date == nb.date(), Booking.start_time == nb.time(),
                                        Booking.status != 'cancelled').first():
                db.session.add(Booking(stadium_id=cid, customer_name='Taken', customer_phone='0750', date=nb.date(), start_time=nb.time(),
                                       end_time=(nb + timedelta(hours=1)).time(), duration_hours=1, final_price=1, status='confirmed'))
        db.session.commit()
    conf3 = guest.get(d['confirmation_url']).get_data(as_text=True)
    m3 = re.search(r"data-body='([^']*)'", conf3)
    expect('data-body=' not in conf3, f'[rebook] nothing free next week: no button ({_html.unescape(m3.group(1)) if m3 else ""})')

# Gift cards
from app.models.gift_card import GiftCard, GiftUse  # noqa: E402
_rl0._hits.clear()
with app.test_client() as guest:
    check(guest, '/gift', label='[gift] ')
    expect('Gift cards' in guest.get('/').get_data(as_text=True), '[gift] in the site menu')
    r = guest.post('/gift', data={'amount': '5000', 'style': 'ivory', 'to_name': 'Sara', 'from_name': 'Ali', 'phone': '07501230000'})
    expect(r.status_code == 400 and 'Choose an amount' in r.get_data(as_text=True), '[gift] too small an amount is refused')
    r = guest.post('/gift', data={'amount': '80000', 'style': 'ivory', 'to_name': 'Sara', 'from_name': 'Ali', 'phone': '07501230000', 'website': 'x'})
    with app.app_context():
        expect(GiftCard.query.count() == 0, '[gift] honeypot stops bots')
    r = guest.post('/gift', data={'amount': 'other', 'amount_custom': '55000', 'style': 'espresso', 'to_name': 'Sara', 'from_name': 'Ali',
                                  'message': 'Happy birthday', 'phone': '07501230000'})
    loc = r.headers.get('Location', '')
    expect(r.status_code == 302 and '/gift/' in loc, '[gift] a gift is asked for')
    with app.app_context():
        g = GiftCard.query.order_by(GiftCard.id.desc()).first()
        gid, gcode, gtoken = g.id, g.code, g.token
        expect(g.status == 'unpaid' and g.amount == 55000 and g.balance == 0, '[gift] it waits unpaid, worth nothing yet')
    page = guest.get(loc).get_data(as_text=True)
    expect('Almost there' in page and gcode not in page and g.number in page, '[gift] unpaid page hides the code, shows the number to pay')
    expect(guest.get(loc).headers.get('X-Robots-Tag') == 'noindex', '[gift] gift pages are kept out of search engines')
    r = guest.post('/gift/check', data={'code': gcode})
    expect('No gift with that code' in r.get_data(as_text=True), '[gift] an unpaid code cannot be checked')
    for i in range(3):
        guest.post('/gift', data={'amount': '40000', 'style': 'ivory', 'to_name': f'P{i}', 'from_name': 'Ali', 'phone': '0750 123 0000'})
    with app.app_context():
        expect(GiftCard.query.filter_by(status='unpaid').count() == 3, '[gift] at most 3 unpaid gifts per phone')
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    check(c, '/admin/gifts', label='[gift] ')
    expect('unpaidGiftsBadge' in c.get('/admin/dashboard').get_data(as_text=True), '[gift] admin menu link with a badge')
    check(c, '/admin/gifts?q=G' + str(gid).zfill(4), label='[gift] find by number ')
    c.post(f'/admin/gifts/{gid}/paid', data={'method': 'card'})
    with app.app_context():
        g = db.session.get(GiftCard, gid)
        expect(g.status == 'active' and g.balance == 55000 and g.paid_method == 'card' and g.expires_on is not None, '[gift] marked paid: active, full value')
    pub = c.get(f'/gift/{gtoken}').get_data(as_text=True)
    expect(gcode in pub and 'Send on WhatsApp' in pub, '[gift] paid gift page shows the code and the share button')
    c.post(f'/admin/gifts/{gid}/use', data={'amount': '20000', 'note': 'court'})
    c.post(f'/admin/gifts/{gid}/use', data={'amount': '99000', 'note': 'too much'})
    with app.app_context():
        g = db.session.get(GiftCard, gid)
        expect(g.balance == 35000 and len(g.uses) == 1, '[gift] taken at the counter; cannot take more than is left')
        use_id = g.uses[0].id
    chk = c.post('/gift/check', data={'code': gcode.lower().replace('-', ' ')}).get_data(as_text=True)
    expect('35,000' in chk, '[gift] balance check works with a loosely typed code')
    c.post(f'/admin/gifts/uses/{use_id}/undo')
    c.post(f'/admin/gifts/uses/{use_id}/undo')
    with app.app_context():
        expect(db.session.get(GiftCard, gid).balance == 55000, '[gift] a mistaken use can be given back, only once')
    c.post(f'/admin/gifts/{gid}/cancel')
    with app.app_context():
        expect(db.session.get(GiftCard, gid).status == 'active', '[gift] giving money back needs a reason')
    c.post(f'/admin/gifts/{gid}/cancel', data={'reason': 'Changed mind'})
    with app.app_context():
        expect(db.session.get(GiftCard, gid).status == 'cancelled', '[gift] a paid, unused gift can be cancelled (money back)')
    # a second gift goes onto a member card: credit only, no new money counted
    r = c.post('/gift', data={'amount': '40000', 'style': 'terracotta', 'to_name': 'Pay', 'from_name': 'Friend', 'phone': '07509990000'})
    with app.app_context():
        g2 = GiftCard.query.order_by(GiftCard.id.desc()).first()
        g2_id = g2.id
    c.post(f'/admin/gifts/{g2_id}/paid', data={'method': 'cash'})
    c.post(f'/admin/gifts/{g2_id}/use', data={'amount': '10000', 'note': 'lounge'})
    pb = payer_bal()
    c.post(f'/admin/gifts/{g2_id}/to-card', data={'card': payer_card})
    with app.app_context():
        g2 = db.session.get(GiftCard, g2_id)
        tx = CardTransaction.query.filter_by(member_id=payer_id).order_by(CardTransaction.id.desc()).first()
        expect(abs(payer_bal() - pb - 30000) < 1 and g2.status == 'used' and g2.balance == 0 and tx.money_in == 0,
               '[gift] the rest goes onto the card as credit, without counting the money twice')
    c.post(f'/admin/gifts/{g2_id}/cancel')
    with app.app_context():
        expect(db.session.get(GiftCard, g2_id).status == 'used', '[gift] a used gift cannot be cancelled')
        g3 = GiftCard.query.filter_by(status='unpaid').first()
        g3.status, g3.balance, g3.expires_on = 'active', 40000, venue_now.date() - timedelta(days=1)
        db.session.commit()
        g3_id = g3.id
    c.post(f'/admin/gifts/{g3_id}/use', data={'amount': '1000'})
    with app.app_context():
        expect(db.session.get(GiftCard, g3_id).balance == 40000, '[gift] an expired gift cannot be used')
    c.post('/admin/website/extras', data={k: '1' for k in site_extras.FLAGS} | {'x_wx_hot': '35', 'x_wx_cold': '5', 'x_gift_months': '6',
                                                                            'x_gift_amounts': '25000, abc, 75000, 5'})
    with app.app_context():
        from app.services import gift_service
        site_content.forget()
        expect(gift_service.amounts() == [25000, 75000] and gift_service.valid_months() == 6, '[gift] amounts and months set in the admin')
set_opt('x_gifts_on', '0')
with app.test_client() as guest:
    expect(guest.get('/gift').status_code == 404 and guest.get(f'/gift/{gtoken}').status_code == 404, '[gift] can be switched off')
set_opt('x_gifts_on', '1')
for lang in ('ar', 'ku'):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        for url in ('/gift', '/gift/check', '/booking/week', f'/gift/{gtoken}'):
            r = check(c, url, label=f'[gift/week {lang}] ')
            expect(b'ws_gift' not in r.data and b'ws_week' not in r.data and b'ws_live' not in r.data, f'[gift/week {lang}] {url} fully translated')
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
        r = check(c, '/admin/gifts', label=f'[gift admin {lang}] ')
        expect(b'gift_' not in r.data.replace(b'gift_id', b'').replace(b'gift-', b''), f'[gift admin {lang}] translated')

from app.utils import rate_limit as _rl  # the extras above used up the per-visitor booking limit
_rl._hits.clear()

# Coach lessons: online booking holds a court, no double booking, staff actions, guest cancel,
# coach schedule, module switch; then the monthly report (numbers, PDF, scheduled email).
with app.test_client() as c:
    from app.models import CoachLesson, CourtBlock as CB
    from app.services.slots import slot_problem
    day2 = date.today() + timedelta(days=3)
    r = c.get(f'/api/coaches/{coach_id}/slots?day={day2}&hours=1').get_json()
    expect(r['success'] and [x['hour'] for x in r['slots']] == [17, 18, 19], '[lessons] public slots follow the coach hours')
    r = c.post('/coaches/book', data={'coach_id': coach_id, 'day': day2.isoformat(), 'hour': 17, 'hours': 2,
                                      'name': 'Lesson Guest', 'phone': '0750 444 5566', 'level': 'intermediate'})
    expect(r.status_code == 302 and '/lessons/' in r.headers.get('Location', ''), '[lessons] guest books a 2-hour lesson')
    with app.app_context():
        lg = CoachLesson.query.filter_by(player_name='Lesson Guest').first()
        lg_id, lg_token = lg.id, lg.token
        expect(lg.status == 'pending' and lg.price == 60000 and lg.court_block is not None
               and lg.court_block.kind == 'lesson', '[lessons] pending, priced per hour, court held')
        expect(slot_problem(lg.stadium_id, lg.start_at, 1) is not None, '[lessons] the held court is not bookable')
    r = c.get(f'/api/coaches/{coach_id}/slots?day={day2}&hours=1').get_json()
    expect([x['hour'] for x in r['slots']] == [19], '[lessons] the coach cannot be double-booked')
    r = c.post('/coaches/book', data={'coach_id': coach_id, 'day': day2.isoformat(), 'hour': 18, 'hours': 1,
                                      'name': 'Clash', 'phone': '07500000001'})
    with app.app_context():
        expect(CoachLesson.query.filter_by(player_name='Clash').count() == 0, '[lessons] clashing request refused')
    r = c.post('/coaches/book', data={'coach_id': coach_id, 'day': day2.isoformat(), 'hour': 21, 'hours': 1,
                                      'name': 'Off Hours', 'phone': '07500000002'})
    with app.app_context():
        expect(CoachLesson.query.filter_by(player_name='Off Hours').count() == 0, '[lessons] outside teaching hours refused')
    page = c.get(f'/lessons/{lg_token}')
    expect(page.status_code == 200 and 'no-store' in page.headers.get('Cache-Control', ''), '[lessons] status page private')

with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    c.post(f'/admin/lessons/{lg_id}/status', data={'action': 'confirm'})
    c.post(f'/admin/lessons/{lg_id}/paid', data={'amount': '60000', 'method': 'card'})
    with app.app_context():
        lg = db.session.get(CoachLesson, lg_id)
        expect(lg.status == 'confirmed' and lg.paid_amount == 60000 and lg.paid_method == 'card', '[lessons] confirm and take payment')
    body = c.get(f'/coach/{coach_token}').get_data(as_text=True)
    expect('Lesson Guest' in body and 'Smoke Player' in body, '[lessons] coach schedule lists their lessons')
    rep = c.get('/admin/reports').get_data(as_text=True)
    expect('60,000' in rep, '[lessons] reports count paid lesson money')
    # staff booking outside the weekly hours, on a chosen court
    c.post('/admin/lessons', data={'coach_id': coach_id, 'day': day2.isoformat(), 'hour': 21, 'hours': 1, 'name': 'Staff Booked',
                                   'phone': '07500000003', 'any_time': '1', 'stadium_id': 2, 'price': '25000'})
    with app.app_context():
        sb = CoachLesson.query.filter_by(player_name='Staff Booked').first()
        expect(sb is not None and sb.status == 'confirmed' and sb.stadium_id == 2 and sb.price == 25000,
               '[lessons] staff books any time on a chosen court')
        sb_id = sb.id
    c.post(f'/admin/lessons/{sb_id}/status', data={'action': 'cancel', 'reason': 'Smoke'})
    with app.app_context():
        sb = db.session.get(CoachLesson, sb_id)
        expect(sb.status == 'cancelled' and CB.query.filter_by(lesson_id=sb_id).count() == 0, '[lessons] cancel frees the court')
    # lesson court blocks are not shown or removable as closures
    with app.app_context():
        blk = CB.query.filter_by(lesson_id=lg_id).first().id
    c.post(f'/admin/court-closures/{blk}/delete')
    with app.app_context():
        expect(db.session.get(CB, blk) is not None, '[lessons] a lesson hold cannot be reopened from closures')
    # coach settings: save hours from the grid
    form = {'takes_lessons': '1', 'lesson_price': '35000', 'phone': '07501239999', 'h_0_16': '1', 'h_0_17': '1'}
    c.post(f'/admin/coaches/{coach_id}/lessons', data=form)
    with app.app_context():
        co = db.session.get(Coach, coach_id)
        expect(co.hours_for(0) == [16, 17] and co.hours_for(1) == [] and co.lesson_price == 35000, '[lessons] coach hours saved')
        co.set_weekly_hours({d: [17, 18, 19] for d in range(7)})
        db.session.commit()

with app.test_client() as c:  # guest cancels their own lesson
    c.post(f'/lessons/{lg_token}/cancel')
    with app.app_context():
        expect(db.session.get(CoachLesson, lg_id).status == 'cancelled', '[lessons] guest cancels online')

with app.app_context():
    s = Settings.query.first()
    s.module_training = False
    db.session.commit()
with app.test_client() as c:
    expect(c.get('/coaches').status_code == 404 and c.get(f'/coach/{coach_token}').status_code == 404,
           '[lessons] Training module off hides the lesson pages')
with app.app_context():
    s = Settings.query.first()
    s.module_training = True
    db.session.commit()

# Monthly report
import smtplib  # noqa: E402
from app.services import monthly_report as mr  # noqa: E402
mail_out = []


class _FakeSMTP:
    def __init__(self, *a, **k): pass
    def ehlo(self): pass
    def has_extn(self, n): return False
    def login(self, *a): pass
    def send_message(self, m): mail_out.append(m)
    def __enter__(self): return self
    def __exit__(self, *a): pass


with app.app_context():
    y, m = date.today().year, date.today().month
    data = mr.collect(y, m)
    expect(data['sources']['lessons'] >= 60000 and len(data['daily']) >= 28, '[report] month numbers include lessons')
    pdf = mr.build_pdf(data)
    expect(pdf[:5] == b'%PDF-' and len(pdf) > 5000, '[report] PDF builds')
smtplib.SMTP = _FakeSMTP
os.environ.update(SMTP_HOST='smtp.smoke.test', SMTP_FROM='reports@alpago.test')
with app.app_context():
    s = Settings.query.first()
    s.monthly_report_on, s.report_emails, s.monthly_report_last = True, 'owner@alpago.test', None
    db.session.commit()
first_of_next = (date.today().replace(day=28) + timedelta(days=4)).replace(day=1)
mr.run_scheduled(app, now=datetime.combine(first_of_next, time(9, 7)))
mr.run_scheduled(app, now=datetime.combine(first_of_next, time(10, 7)))
expect(len(mail_out) == 1 and mail_out[0]['To'] == 'owner@alpago.test', '[report] scheduled email sent once')
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    c.post('/admin/settings', data={'report_section': '1', 'report_emails': 'a@x.test; bad, b@x.test'})
    with app.app_context():
        s = Settings.query.first()
        expect(s.report_emails == 'a@x.test, b@x.test' and not s.monthly_report_on, '[report] settings save recipients and switch')
    c.post('/admin/reports/monthly/send?month=2026-11')
    expect(len(mail_out) == 2 and mail_out[1]['To'] == 'a@x.test, b@x.test', '[report] email it now')
    r = c.get('/admin/reports/monthly.pdf?month=2026-11&download=1')
    expect(r.mimetype == 'application/pdf' and 'attachment' in r.headers.get('Content-Disposition', ''), '[report] download')
os.environ.pop('SMTP_HOST', None)

# Owner phone dashboard
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    r = c.get('/admin/owner')
    expect(r.status_code == 200 and b'manifest_owner.json' in r.data and b'owLive' in r.data, '[owner] page renders')
    r = c.get('/admin/owner/api/live')
    d = r.get_json() or {}
    expect(r.status_code == 200 and d.get('success') and 'no-store' in r.headers.get('Cache-Control', ''), '[owner] live api')
    expect(all(k in d for k in ('today', 'curve', 'feed', 'courts', 'heat', 'top', 'week')), '[owner] api has every section')
    td = d.get('today', {})
    expect(td.get('total') == sum(td.get('sources', {}).values()), '[owner] today total = sum of sources')
    expect(len(d['heat']['grid']) == 7 and all(len(row) == len(d['heat']['hours']) for row in d['heat']['grid']), '[owner] heat map 7 x hours')
    expect(len(d['curve']['today']) == len(d['curve']['hours']) == len(d['curve']['last_week']), '[owner] curve lengths match')
    expect(d['week']['this']['revenue'] >= td['total'] and len(d['week']['this']['daily']) == 7, '[owner] week includes today')
    expect(len(d['courts']) >= 1 and all(x['state'] in ('playing', 'booked', 'lesson', 'closed', 'free') for x in d['courts']), '[owner] court states')
    with c.session_transaction() as sess_tx:
        sess_tx['lang'] = 'ar'
    r = c.get('/admin/owner')
    expect(r.status_code == 200 and 'اليوم حتى الآن'.encode() in r.data and b'dir="rtl"' in r.data, '[owner] arabic page')
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(staff_id)
        sess_tx['_fresh'] = True
    check(c, '/admin/owner', expect=(302,), label='[staff-denied] ')
    check(c, '/admin/owner/api/live', expect=(302, 403), label='[staff-denied] ')
with app.test_client() as c:
    check(c, '/admin/owner', expect=(302,), label='[anon] ')

with app.test_client() as c:  # staff with POS access only can still use the counter screen
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(staff_id)
        sess_tx['_fresh'] = True
    check(c, f'/pos/cards?q={card_no}', label='[staff] ')

with app.test_client() as c:
    check(c, '/admin/dashboard', expect=(302,), label='[anon] ')
    check(c, '/pos/', expect=(302,), label='[anon] ')
    check(c, '/auth/login', label='[anon] ')
    check(c, '/tournaments', label='[anon] ')
    check(c, '/waitlist', label='[anon] ')
    check(c, '/admin/waitlist', expect=(302,), label='[anon] ')

# Members pages, card types, offers, loyalty settings and the member's own card page: no key names left
with app.app_context():
    from app.models.membership import MemberOffer
    db.session.add(MemberOffer(title='Smoke bonus', kind='topup_bonus', value=10))
    db.session.commit()
for lang in ('en', 'ar', 'ku'):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
        detail = c.get(f'/admin/members/{mem_id}?new=1').get_data(as_text=True)
        link = re.search(r'id="cardLink"[^>]*>\s*([^<\s]+)', detail)
        pages = {'member': detail}
        for url in ('/admin/members', '/admin/card-types', '/admin/member-offers', '/admin/settings'):
            pages[url] = c.get(url).get_data(as_text=True)
        if link:
            pages['card'] = c.get(link.group(1).split('://', 1)[-1].split('/', 1)[-1].join(['/', ''])).get_data(as_text=True)
        expect(link and 'card' in pages and len(pages['card']) > 1000, f'[members {lang}] the member card page opens')
        texts = [re.sub(r'<[^>]+>', ' ', re.sub(r'(?s)<(script|style)\b.*?</\1>', ' ', page)) for page in pages.values()]
        raw = sorted({k for text in texts for k in re.findall(r'(?<![\w@./-])[a-z]+(?:_[a-z0-9]+)+(?![\w@./-])', text)})
        expect(not raw, f'[members {lang}] no untranslated keys' + (f': {raw}' if raw else ''))

# Public website
with app.app_context():
    s = Settings.query.first()
    s.module_members = s.module_tournaments = True
    db.session.commit()
for lang in ('en', 'ar', 'ku'):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        for url in ('/', '/about', '/contact', '/membership', '/booking/', '/store/'):
            r = check(c, url, label=f'[site {lang}] ')
            expect(b'ws_' not in r.data.replace(b'ws_hero', b''), f'[site {lang}] {url} has no untranslated keys')
for lang, word in (('en', 'Card types'), ('ar', 'أنواع البطاقات'), ('ku', 'جۆرێن کارتان')):
    with app.test_client() as c:  # the admin menu shows real names for the members section, not key names
        c.get(f'/set-language/{lang}')
        with c.session_transaction() as sess_tx:
            sess_tx['_user_id'] = str(admin_id)
            sess_tx['_fresh'] = True
        page = c.get('/admin/dashboard').get_data(as_text=True)
        expect(word in page and not any(k in page for k in ('nav_members', '>card_types', 'member_offers<')),
               f'[admin menu {lang}] members section is translated')
with app.test_client() as c:
    from datetime import date, timedelta
    day = (date.today() + timedelta(days=6)).isoformat()
    with app.app_context():
        from app.models.stadium import Stadium
        court = Stadium.query.filter_by(is_active=True, show_in_booking=True).first()
        court_id, court_price = court.id, court.price_per_hour
    slots = c.get(f'/booking/api/get-slots/{court_id}/{day}').get_json() or []
    free = [x for x in slots if not (x['is_booked'] or x['is_blocked'] or x['is_past'] or x['is_discount'])]
    if court_price:
        expect(all(x['price'] == court_price for x in free), '[site] online price follows the court price')
    r = c.post('/booking/api/create-booking', json={'stadium_id': court_id, 'date': day, 'start_hour': free[-1]['hour'],
                                                    'duration_hours': 1, 'customer_name': 'Web Guest',
                                                    'customer_phone': '07501234567'})
    d = r.get_json() or {}
    expect(r.status_code == 201 and d.get('booking_code', '').startswith('ALP-'), '[site] booking returns its code')
    conf = d.get('confirmation_url', '')
    r = c.get(conf)
    expect(r.status_code == 200 and d.get('booking_code', '').encode() in r.data, '[site] confirmation with code')
    check(c, conf.split('?')[0], expect=(404,), label='[site no code] ')
    check(c, conf.split('?')[0] + '?code=ALP-NOPE00', expect=(404,), label='[site wrong code] ')
    # the booking API follows Admin: hidden courts and closed hours are refused, not just hidden in the page
    guest = {'date': day, 'duration_hours': 1, 'customer_name': 'API Guest', 'customer_phone': '07501112222'}
    with app.app_context():
        from app.models.stadium import Stadium
        st = db.session.get(Stadium, court_id)
        st.show_in_booking = False
        s = Settings.query.first()
        old_hours = (s.opening_hour, s.closing_hour)
        s.opening_hour, s.closing_hour = 9, 23
        db.session.commit()
    r = c.post('/booking/api/create-booking', json={**guest, 'stadium_id': court_id, 'start_hour': 19})
    expect(r.status_code == 404, '[site] a court hidden from online booking cannot be booked through the API')
    with app.app_context():
        db.session.get(Stadium, court_id).show_in_booking = True
        db.session.commit()
    hours = [x['hour'] for x in c.get(f'/booking/api/get-slots/{court_id}/{day}').get_json() or []]
    expect(hours == list(range(9, 23)), '[site] a venue closing before midnight offers only its open hours')
    for start, dur in ((4, 1), (22, 2)):
        r = c.post('/booking/api/create-booking', json={**guest, 'stadium_id': court_id, 'start_hour': start,
                                                        'duration_hours': dur})
        expect(r.status_code == 400, f'[site] booking {start}:00 for {dur}h outside opening hours is refused')
    with app.app_context():
        s = Settings.query.first()
        s.opening_hour, s.closing_hour = old_hours
        db.session.commit()
with app.test_client() as c:  # no cancel requests: the page and the status are gone; staff cancel directly
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    check(c, '/admin/cancel-requests', expect=(404,), label='[no cancel requests] ')
    with app.app_context():
        b = Booking.query.filter(Booking.status.in_(('pending', 'confirmed'))).first()
        b_id, b_status = b.id, b.status
    r = c.post(f'/admin/api/booking/{b_id}/status', json={'status': 'pending_cancel'})
    expect(r.status_code == 400, '[no cancel requests] the status cannot be set any more')
    expect(c.post(f'/admin/api/booking/{b_id}/approve-cancel').status_code == 404, '[no cancel requests] approve route gone')
    expect('Cancel requests' not in c.get('/admin/dashboard').get_data(as_text=True), '[no cancel requests] not in the menu')
    expect('cancel_requests' not in (c.get('/admin/dashboard/live-data').get_json() or {}).get('counts', {}),
           '[no cancel requests] no badge count')
with app.test_client() as c:  # the venue has no gaming: its pages are gone from the website, admin and till
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    for url in ('/booking/gaming', '/admin/gaming-stations', '/admin/gaming-bookings'):
        check(c, url, expect=(404,), label='[no gaming] ')
    expect(c.post('/booking/gaming/api/create', json={}).status_code == 404, '[no gaming] booking API is gone')
    pos = c.get('/pos/').get_data(as_text=True)
    expect('data-start-gaming' not in pos, '[no gaming] the till has no gaming stations')
    expect('gaming' not in c.get('/admin/settings').get_data(as_text=True).lower(), '[no gaming] no gaming switch in Settings')
with app.test_client() as c:  # website photos are saved, shown and removed (in a temp static folder)
    import io
    from PIL import Image
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    real_static = app.static_folder
    app.static_folder = os.path.join(tmp, 'static')
    try:
        buf = io.BytesIO()
        Image.new('RGB', (64, 40), (181, 157, 122)).save(buf, 'PNG')
        buf.seek(0)
        r = c.post('/admin/settings/site-photo/hero', data={'photo': (buf, 'hero.png')}, content_type='multipart/form-data')
        saved = os.path.join(app.static_folder, 'uploads', 'site', 'hero.webp')
        expect(r.status_code == 302 and os.path.exists(saved), '[site] hero photo saved as webp')
        expect(b'/static/uploads/site/hero.webp' in c.get('/').data, '[site] home uses the uploaded photo')
        r = c.post('/admin/settings/site-photo/hero', data={'photo': (io.BytesIO(b'not an image'), 'x.png')},
                   content_type='multipart/form-data')
        expect(r.status_code == 302, '[site] bad photo is refused politely')
        c.post('/admin/settings/site-photo/hero', data={'remove': '1'})
        expect(not os.path.exists(saved), '[site] hero photo removed')
        check(c, '/admin/settings', label='[site] ')
    finally:
        app.static_folder = real_static
with app.test_client() as c:
    r = c.post('/admin/settings/site-photo/hero', data={'remove': '1'})
    expect(r.status_code == 302 and '/auth/login' in r.headers.get('Location', ''), '[site] photo upload needs login')
    check(c, '/admin/website', expect=(302,), label='[anon] ')
    r = c.post('/admin/website/texts', data={'keys': 'ws_hero_title', 'ws_hero_title__en': 'Hacked'})
    expect(r.status_code == 302 and '/auth/login' in r.headers.get('Location', ''), '[website] text save needs login')

# Admin > Website: texts, colours, sections, the moving bar
with app.test_client() as c:
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    for tab in ('texts', 'look', 'photos'):
        check(c, f'/admin/website?tab={tab}', label='[website] ')
    check(c, '/admin/website?tab=texts&q=court', label='[website] ')
    check(c, '/admin/website?tab=texts&group=Store', label='[website] ')
    c.get('/set-language/en')
    c.post('/admin/website/texts', data={'keys': ['ws_hero_title', 'ws_bar_items'],
                                         'ws_hero_title__en': 'Smoke <b>title</b>', 'ws_hero_title__ar': '', 'ws_hero_title__ku': '',
                                         'ws_bar_items__en': 'First news\r\nSecond news', 'ws_bar_items__ar': '', 'ws_bar_items__ku': ''})
    home = c.get('/').data
    expect(b'Smoke &lt;b&gt;title&lt;/b&gt;' in home, '[website] edited text is live and escaped')
    expect(b'<li>Second news</li>' in home, '[website] moving bar shows the edited messages')
    c.get('/set-language/ar')
    expect('نادي بادل · دهوك'.encode() in c.get('/').data, '[website] other languages keep their text')
    c.get('/set-language/en')
    # A text that loses its {placeholder} is refused; the hero price keeps its markup and escapes the rest.
    c.post('/admin/website/texts', data={'keys': 'ws_hero_price', 'ws_hero_price__en': 'No price here'})
    expect(b'No price here' not in c.get('/').data, '[website] text without its {placeholder} is refused')
    c.post('/admin/website/texts', data={'keys': 'ws_hero_price',
                                         'ws_hero_price__en': '<script>x</script> {price} / {each}'})
    home = c.get('/').data
    expect(b'&lt;script&gt;' in home and b'<script>x' not in home, '[website] placeholder text cannot inject HTML')
    c.post('/admin/website/texts/reset/ws_hero_price')
    c.post('/admin/website/look', data={'color_primary': '#112233', 'color_bg': 'F6F1EA', 'color_dark': '#161412',
                                        'bar_on': '1', 'sections': ['price', 'doors', 'intro', 'courts', 'academy', 'lounge', 'plan'],
                                        'store_delivery_fee': '7000'})
    home = c.get('/').data
    expect(b'--ws-primary: #112233' in home, '[website] brand colour is applied')
    expect(b'id="visitTitle"' not in home and b'id="planTitle"' in home, '[website] a home section can be hidden')
    c.post('/admin/website/look', data={'color_primary': 'red;}body{x', 'color_bg': '#F6F1EA', 'color_dark': '#161412'})
    home = c.get('/').data
    expect(b'red;}' not in home and b'--ws-primary: #112233' in home, '[website] a bad colour is refused')
    expect(b'class="ws-bar"' not in home, '[website] moving bar can be switched off')
    c.post('/admin/website/look', data={'reset_colors': '1'})
    expect(b'--ws-primary: #B4532F' in c.get('/').data, '[website] colours reset to the brand')
    # Home video: built-in by default, can be switched off, replaced and restored
    home = c.get('/').data
    expect(b'data-ws-video' in home and b'/static/media/hero.mp4' in home, '[video] home plays the built-in video')
    expect(b'is-tinted' in home, '[video] tinted by default')
    expect(b'data-start="0.0" data-end="7.5"' in home, '[video] loops the court-only part (0-7.5 s)')
    c.post('/admin/website/video', data={'show': '1', 'tint': '1', 'start': '2', 'end': ''})
    expect(b'data-start="2.0" data-end="0.0"' in c.get('/').data, '[video] loop part is editable')
    expect(b'data-rotate="0"' in c.get('/').data, '[video] turning on phones can be switched off')
    c.post('/admin/website/video', data={'show': '1', 'tint': '1', 'rotate': '1', 'start': '0', 'end': '7.5'})
    expect(b'data-rotate="1"' in c.get('/').data, '[video] turned on phones held upright')
    check(c, '/admin/website?tab=photos', label='[video] ')
    c.post('/admin/website/video', data={'tint': '1'})
    expect(b'data-ws-video' not in c.get('/').data, '[video] can be switched off')
    real_static = app.static_folder
    app.static_folder = os.path.join(tmp, 'static_v')
    shutil.copytree(os.path.join(real_static, 'media'), os.path.join(app.static_folder, 'media'))
    try:
        import io
        r = c.post('/admin/website/video', data={'show': '1', 'main': (io.BytesIO(b'not a video'), 'x.mp4')},
                   content_type='multipart/form-data')
        expect(not os.path.exists(os.path.join(app.static_folder, 'uploads', 'site', 'hero.mp4')), '[video] a non-MP4 is refused')
        fake = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 64
        c.post('/admin/website/video', data={'show': '1', 'main': (io.BytesIO(fake), 'v.mp4')}, content_type='multipart/form-data')
        home = c.get('/').data
        expect(b'/static/uploads/site/hero.mp4' in home and b'is-tinted' not in home, '[video] uploaded video replaces the built-in one, untinted')
        c.post('/admin/website/video', data={'restore': '1'})
        expect(b'/static/media/hero.mp4' in c.get('/').data, '[video] back to the built-in video')
    finally:
        app.static_folder = real_static
    c.post('/admin/website/video', data={'show': '1', 'tint': '1'})

# Admin > Website > Sponsors: logos and names slide in the moving bar; none shown -> the text messages
with app.app_context():
    from app.models.site_content import SiteOption, Sponsor
    row = SiteOption.query.get('bar_on') or SiteOption(key='bar_on')
    row.value = '1'
    db.session.add(row)
    db.session.commit()
with app.test_client() as c:
    import io
    from PIL import Image
    c.get('/set-language/en')
    with c.session_transaction() as sess_tx:
        sess_tx['_user_id'] = str(admin_id)
        sess_tx['_fresh'] = True
    home = c.get('/').data
    expect(b'ws-bar--sponsors' not in home and b'class="ws-bar"' in home, '[sponsors] none yet: the bar shows its messages')
    check(c, '/admin/website?tab=sponsors', label='[sponsors] ')
    real_static = app.static_folder
    app.static_folder = os.path.join(tmp, 'static_sp')
    try:
        buf = io.BytesIO()
        Image.new('RGBA', (300, 100), (20, 120, 200, 0)).save(buf, 'PNG')
        buf.seek(0)
        r = c.post('/admin/website/sponsors', data={'name': 'Smoke Bank', 'url': 'smokebank.example', 'logo': (buf, 'logo.png')},
                   content_type='multipart/form-data')
        with app.app_context():
            sp = Sponsor.query.filter_by(name='Smoke Bank').first()
            sp_id, sp_logo, sp_url = (sp.id, sp.logo, sp.url) if sp else (None, None, None)
        logo_path = os.path.join(app.static_folder, 'uploads', 'sponsors', sp_logo or 'missing')
        expect(r.status_code == 302 and sp_id and os.path.exists(logo_path) and sp_logo.endswith('.webp'), '[sponsors] added with its logo as webp')
        expect(sp_url == 'https://smokebank.example', '[sponsors] link gets https://')
        c.post('/admin/website/sponsors', data={'name': 'Smoke Cafe'})
        home = c.get('/').data.decode()
        expect('ws-bar--sponsors' in home and 'has-sponsors' in home, '[sponsors] the bar slides the sponsors')
        expect(f'/static/uploads/sponsors/{sp_logo}' in home and 'Smoke Bank' in home and 'Smoke Cafe' in home, '[sponsors] logo and names are shown')
        expect('href="https://smokebank.example"' in home and 'rel="noopener sponsored"' in home, '[sponsors] the sponsor links out')
        expect('class="ws-bar"' not in home and home.count('role="marquee"') == 1, '[sponsors] the messages give way to the sponsors')
        page = c.get('/admin/website?tab=sponsors').data
        expect(b'Smoke Bank' in page and b'Smoke Cafe' in page, '[sponsors] listed in the admin')
        r = c.post('/admin/website/sponsors', data={'id': sp_id, 'name': 'Smoke Bank', 'logo': (io.BytesIO(b'not an image'), 'x.png')},
                   content_type='multipart/form-data')
        expect(r.status_code == 302 and os.path.exists(logo_path), '[sponsors] a bad logo is refused and the old one kept')
        with app.app_context():
            cafe_id = Sponsor.query.filter_by(name='Smoke Cafe').first().id
        c.post('/admin/website/sponsors', data={'id': sp_id, 'name': 'Smoke Bank'})  # switch off
        c.post('/admin/website/sponsors', data={'id': cafe_id, 'name': 'Smoke Cafe'})
        home = c.get('/').data
        expect(b'ws-bar--sponsors' not in home and b'class="ws-bar"' in home, '[sponsors] all hidden: back to the messages')
        c.post(f'/admin/website/sponsors/{sp_id}/delete')
        c.post(f'/admin/website/sponsors/{cafe_id}/delete')
        with app.app_context():
            expect(Sponsor.query.count() == 0, '[sponsors] deleted')
        expect(not os.path.exists(logo_path), '[sponsors] the logo file goes with it')
    finally:
        app.static_folder = real_static
with app.test_client() as c:
    r = c.post('/admin/website/sponsors', data={'name': 'Sneaky'})
    expect(r.status_code == 302 and '/auth/login' in r.headers.get('Location', ''), '[sponsors] adding needs login')
    with app.app_context():
        expect(Sponsor.query.filter_by(name='Sneaky').count() == 0, '[sponsors] nothing added by a visitor')

# Store: product list, bag, checkout, order (needs a product on the website)
with app.app_context():
    from app.models.product import Product
    from app.models.category import Category
    from app.models.order import Order
    s = Settings.query.first()
    s.module_store = True
    hidden_cat = Category(name_ku='Bar', name_en='Bar drinks', show_on_website=False)
    shop_cat = Category(name_ku='Gear', name_en='Gear', show_on_website=True)
    db.session.add_all([hidden_cat, shop_cat])
    db.session.flush()
    racket = Product(name_ku='Racket', name_en='Smoke racket', price=95000, stock=2, category_id=shop_cat.id)
    drink = Product(name_ku='Cola', name_en='Smoke cola', price=1000, stock=50, category_id=hidden_cat.id)
    db.session.add_all([racket, drink])
    db.session.commit()
    racket_id, drink_id = racket.id, drink.id
with app.test_client() as c:
    c.get('/set-language/en')
    page = c.get('/store/').data
    expect(b'Smoke racket' in page and b'Smoke cola' not in page, '[store] list hides products of a hidden category')
    check(c, f'/store/product/{racket_id}', label='[store] ')
    check(c, f'/store/product/{drink_id}', expect=(404,), label='[store hidden] ')
    r = c.post('/store/cart/add', json={'product_id': racket_id, 'quantity': 3})
    expect(r.status_code == 400, '[store] cannot add more than the stock')
    r = c.post('/store/cart/add', json={'product_id': racket_id, 'quantity': 1})
    expect((r.get_json() or {}).get('total_items') == 1, '[store] add to bag')
    check(c, '/store/cart', label='[store] ')
    checkout = c.get('/store/checkout').data
    expect(b'7,000' in checkout, '[store] checkout shows the delivery fee from Admin > Website')
    r = c.post('/store/place-order', data={'customer_name': 'Web Buyer', 'customer_phone': '07501112233',
                                           'delivery_method': 'delivery', 'area': 'Malta', 'address': 'Street 1'})
    loc = r.headers.get('Location', '')
    expect(r.status_code == 302 and '/store/order-success/' in loc, '[store] order placed')
    page = c.get(loc).data
    expect(b'Web Buyer' not in page and b'07501112233' in page, '[store] order page for the buyer')
    with app.app_context():
        o = Order.query.filter_by(customer_name='Web Buyer').first()
        expect(o is not None and o.total_price == 95000 + 7000, '[store] order total includes delivery')
        expect(Product.query.get(racket_id).stock == 1, '[store] stock goes down')
        order_id = o.id if o else 0
with app.test_client() as c:
    check(c, f'/store/order-success/{order_id}', expect=(404,), label='[store other visitor] ')
for lang in ('ar', 'ku'):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        c.post('/store/cart/add', json={'product_id': racket_id, 'quantity': 1})
        for url in ('/store/', f'/store/product/{racket_id}', '/store/cart', '/store/checkout'):
            r = check(c, url, label=f'[store {lang}] ')
            expect(b'ws_' not in r.data, f'[store {lang}] {url} has no untranslated keys')

# Store on WhatsApp: product buttons, the message in each language, and the bag saved as an order
from urllib.parse import unquote  # noqa: E402
with app.app_context():
    s = Settings.query.first()
    s.whatsapp = '0750 123 4567'
    Product.query.get(racket_id).stock = 3
    db.session.commit()
wa_text = lambda resp: unquote(resp.headers.get('Location', '').split('?text=', 1)[-1])  # noqa: E731
with app.test_client() as c:
    c.get('/set-language/en')
    page = c.get(f'/store/product/{racket_id}').data
    expect(f'/store/whatsapp/product/{racket_id}'.encode() in page, '[store wa] product page has Order on WhatsApp')
    expect(f'/store/whatsapp/product/{racket_id}'.encode() in c.get('/store/').data, '[store wa] product cards link to WhatsApp')
    r = c.get(f'/store/whatsapp/product/{racket_id}?qty=2')
    text = wa_text(r)
    expect(r.status_code == 302 and r.headers['Location'].startswith('https://wa.me/9647501234567?text='),
           '[store wa] product goes to the venue WhatsApp (07xx becomes 964)')
    expect('I would like to order' in text and 'Smoke racket × 2' in text and '190,000' in text
           and f'/store/product/{racket_id}' in text, '[store wa] message has the item, quantity, price and link')
    expect('× 3' in wa_text(c.get(f'/store/whatsapp/product/{racket_id}?qty=50')), '[store wa] quantity capped at the stock')
    check(c, f'/store/whatsapp/product/{drink_id}', expect=(404,), label='[store wa hidden] ')
    c.post('/store/cart/add', json={'product_id': racket_id, 'quantity': 2})
    page = c.get('/store/cart').data
    expect(b'/store/whatsapp/order' in page and b'/store/checkout' in page, '[store wa] bag offers WhatsApp and checkout')
    r = c.post('/store/whatsapp/order')
    loc = r.headers.get('Location', '')
    expect(r.status_code == 302 and '/store/order-success/' in loc, '[store wa] bag order saved')
    page = c.get(loc).data.decode()
    expect('Send on WhatsApp' in page and 'https://wa.me/9647501234567?text=' in page and 'sessionStorage' in page,
           '[store wa] order page opens WhatsApp')
    expect('Order+number' in page or 'Order%20number' in page, '[store wa] WhatsApp message carries the order number')
    expect((c.get('/store/cart/count').get_json() or {}).get('count') == 0, '[store wa] bag emptied')
    with app.app_context():
        o = Order.query.order_by(Order.id.desc()).first()
        expect(o.customer_name == 'WhatsApp customer' and o.status == 'pending' and o.total_price == 190000
               and len(o.items) == 1 and o.items[0].quantity == 2, '[store wa] order in Admin > Orders')
        expect(Product.query.get(racket_id).stock == 1, '[store wa] stock goes down')
for lang, hello in (('ar', 'مرحباً ألباغو'), ('ku', 'سلاڤ ئالپاگۆ')):
    with app.test_client() as c:
        c.get(f'/set-language/{lang}')
        expect(hello in wa_text(c.get(f'/store/whatsapp/product/{racket_id}')), f'[store wa {lang}] message in {lang}')
        c.post('/store/cart/add', json={'product_id': racket_id, 'quantity': 1})
        for url in (f'/store/product/{racket_id}', '/store/cart'):
            r = check(c, url, label=f'[store wa {lang}] ')
            expect(b'ws_' not in r.data and b'/store/whatsapp/' in r.data, f'[store wa {lang}] {url} has the WhatsApp button, translated')

shutil.rmtree(tmp, ignore_errors=True)
print('\n%d failure(s)' % len(failures))
for f in failures:
    print('-' * 70)
    print(f)
sys.exit(1 if failures else 0)
