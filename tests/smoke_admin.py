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
