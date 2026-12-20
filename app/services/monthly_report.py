"""The owner's monthly report: one PDF with the month's money, courts, shop,
lessons and members, compared with the month before, emailed automatically.

collect(year, month)  -> plain dict of the numbers (also used by tests)
build_pdf(data)       -> PDF bytes
send(month, to)       -> emails the PDF over SMTP (settings in .env, see .env.example)
run_scheduled(app)    -> called hourly by the scheduler; sends last month's report once
"""
import io
import os
import smtplib
import ssl
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from app import db
from app.utils.brand import logo_svg
from app.utils.formatting import format_clock, format_hour

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'assets', 'fonts')
SEND_FROM_HOUR = 8          # local time; the report for last month goes out from 08:00 on the 1st

# Brand colours (RGB)
ESPRESSO = (58, 46, 37)
KUMMEL = (181, 157, 122)
IVORY = (247, 243, 236)
SAND = (227, 220, 210)
TAUPE = (122, 108, 94)
GRID = (236, 231, 223)
GOOD = (46, 125, 70)
BAD = (176, 58, 46)


# ===========================================================================
# Numbers
# ===========================================================================
def month_bounds(year, month):
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    return first, last, datetime.combine(first, datetime.min.time()), datetime.combine(last, datetime.max.time())


def previous_month(today=None):
    today = today or date.today()
    first = today.replace(day=1) - timedelta(days=1)
    return first.year, first.month


def parse_month(value):
    """'2026-11' -> (2026, 11); None when invalid."""
    try:
        y, m = (int(x) for x in (value or '').split('-'))
        date(y, m, 1)
        return y, m
    except (TypeError, ValueError):
        return None


def _money_totals(first, last, start, end):
    """Revenue by source for a date range, using the same rules as the Reports page."""
    from app.models.booking import Booking
    from app.models.coach_lesson import CoachLesson
    from app.models.order import Order
    from app.models.pos_session import POSSession

    daily = defaultdict(float)
    bookings = Booking.query.filter(Booking.date >= first, Booking.date <= last,
                                    Booking.status.in_(['confirmed', 'completed'])).all()
    for b in bookings:
        daily[b.date] += b.final_price or 0
    orders = Order.query.filter(Order.created_at >= start, Order.created_at <= end,
                                Order.status.in_(['confirmed', 'completed', 'delivered'])).all()
    for o in orders:
        daily[o.created_at.date()] += o.total_price or 0
    sessions = POSSession.query.filter(POSSession.created_at >= start, POSSession.created_at <= end,
                                       POSSession.status == 'paid').all()
    pos_net = 0
    for s in sessions:
        net = s.get_net_total()
        pos_net += net
        daily[s.created_at.date()] += net
    lessons = CoachLesson.query.filter(CoachLesson.paid_at >= start, CoachLesson.paid_at <= end,
                                       CoachLesson.paid_amount > 0).all()
    for x in lessons:
        daily[x.paid_at.date()] += x.paid_amount or 0
    # Membership card fees: the card price beyond the credit it loads (credit counts when spent)
    from app.services.membership_service import card_fee_rows
    fees = card_fee_rows(start, end)
    for tx, fee in fees:
        daily[tx.created_at.date()] += fee
    by_source = {
        'bookings': sum(b.final_price or 0 for b in bookings),
        'pos': pos_net,
        'store': sum(o.total_price or 0 for o in orders),
        'lessons': sum(x.paid_amount or 0 for x in lessons),
        'cards': sum(fee for _tx, fee in fees),
    }
    return by_source, daily, bookings, sessions, lessons


def collect(year, month):
    from app.models.coach_lesson import CoachLesson
    from app.models.expense import Expense
    from app.models.manual_debt import ManualDebt
    from app.models.membership import CardTransaction, Member
    from app.models.pos_order import POSOrderItem, POSOrder
    from app.models.settings import Settings
    from app.models.stadium import Stadium
    from app.utils.hours import venue_hours

    s = Settings.query.first()
    first, last, start, end = month_bounds(year, month)
    py, pm = (first - timedelta(days=1)).year, (first - timedelta(days=1)).month
    pfirst, plast, pstart, pend = month_bounds(py, pm)

    sources, daily, bookings, sessions, lessons_paid = _money_totals(first, last, start, end)
    prev_sources, _pd, prev_bookings, _ps, _pl = _money_totals(pfirst, plast, pstart, pend)
    revenue, prev_revenue = sum(sources.values()), sum(prev_sources.values())

    expenses = Expense.query.filter(Expense.date >= first, Expense.date <= last).all()
    prev_expenses = sum(e.amount or 0 for e in Expense.query.filter(Expense.date >= pfirst, Expense.date <= plast).all())
    exp_total = sum(e.amount or 0 for e in expenses)
    exp_cat = Counter()
    for e in expenses:
        known = e.category in Expense.get_categories()
        exp_cat[e.category.replace('_', ' ').capitalize() if known else (e.category or 'Other')] += e.amount or 0

    # Payments at the till (split bills count each part under its own method).
    methods = Counter()
    for sess in sessions:
        for k, v in (sess.payment_breakdown() or {}).items():
            methods[k] += v or 0
    refunds = sum(sess.get_refunded_total() for sess in sessions)

    # Courts
    courts = Stadium.query.filter_by(is_active=True).order_by(Stadium.sort_order, Stadium.id).all()
    open_hours = len(venue_hours(s)) if s else 16
    days = (last - first).days + 1
    by_court = {c.id: {'name': c.name, 'bookings': 0, 'hours': 0, 'revenue': 0} for c in courts}
    hours_count, weekday_count = Counter(), Counter()
    for b in bookings:
        row = by_court.setdefault(b.stadium_id, {'name': b.stadium.name if b.stadium else '—', 'bookings': 0,
                                                 'hours': 0, 'revenue': 0})
        row['bookings'] += 1
        row['hours'] += b.duration_hours or 0
        row['revenue'] += b.final_price or 0
        for i in range(max(1, b.duration_hours or 1)):
            hours_count[(b.start_time.hour + i) % 24] += 1
        weekday_count[b.date.weekday()] += 1
    court_hours = sum(r['hours'] for r in by_court.values())
    capacity = open_hours * days * max(1, len(courts))

    # Lessons held this month (by lesson day) and money taken for lessons (by paid date)
    held = CoachLesson.query.filter(CoachLesson.day >= first, CoachLesson.day <= last).all()
    coach_hours = Counter()
    for x in held:
        if x.status in ('confirmed', 'completed'):
            coach_hours[x.coach.name] += x.hours

    # Shop items sold at the till
    items = (db.session.query(POSOrderItem)
             .join(POSOrder, POSOrderItem.order_id == POSOrder.id)
             .filter(POSOrder.session_id.in_([x.id for x in sessions] or [-1])).all())
    products = defaultdict(lambda: [0, 0.0])
    for it in items:
        name = it.product.get_name('en') if it.product else '—'
        products[name][0] += it.quantity or 0
        products[name][1] += (it.quantity or 0) * (it.price or 0)
    top_products = sorted(products.items(), key=lambda kv: -kv[1][1])[:6]

    # Membership cards
    tx = CardTransaction.query.filter(CardTransaction.created_at >= start, CardTransaction.created_at <= end).all()
    members = {
        'sold': sum(1 for t in tx if t.kind == 'purchase'),
        'renewed': sum(1 for t in tx if t.kind == 'renewal'),
        'money_in': sum(t.money_in or 0 for t in tx),
        'credit_spent': -sum(t.credit_change or 0 for t in tx if t.kind == 'spend'),
        'outstanding': sum(m.balance or 0 for m in Member.query.all()),
        'total': Member.query.count(),
    }

    from app.services import gift_service
    gifts = gift_service.money_report(start, end)
    money_held = {'cards': members['outstanding'], 'gifts': gift_service.open_value()}

    debts = ManualDebt.query.all()
    open_debt = sum(max(0, (d.amount or 0) - (d.paid_amount or 0)) for d in debts)

    def change(now, before):
        return None if not before else (now - before) / abs(before) * 100

    profit, prev_profit = revenue - exp_total, prev_revenue - prev_expenses
    return {
        'site': (s.site_name if s and s.site_name else 'Alpago'),
        'year': year, 'month': month, 'label': first.strftime('%B %Y'), 'prev_label': pfirst.strftime('%B %Y'),
        'first': first, 'last': last,
        'revenue': revenue, 'prev_revenue': prev_revenue, 'revenue_change': change(revenue, prev_revenue),
        'sources': sources, 'prev_sources': prev_sources,
        'expenses': exp_total, 'prev_expenses': prev_expenses,
        'expense_categories': exp_cat.most_common(6),
        'profit': profit, 'prev_profit': prev_profit, 'profit_change': change(profit, prev_profit),
        'daily': [(first + timedelta(days=i), daily.get(first + timedelta(days=i), 0)) for i in range(days)],
        'methods': {'cash': methods.get('cash', 0), 'card': methods.get('card', 0), 'credit': methods.get('credit', 0),
                    'gift': methods.get('gift', 0),
                    'debt': methods.get('debt', 0)},
        'bills': len(sessions), 'refunds': refunds,
        'bookings': len(bookings), 'prev_bookings': len(prev_bookings),
        'bookings_change': change(len(bookings), len(prev_bookings)),
        'court_hours': court_hours, 'occupancy': (court_hours / capacity * 100) if capacity else 0,
        'courts': sorted(by_court.values(), key=lambda r: -r['hours']),
        'busy_hours': hours_count.most_common(3),
        'busy_weekday': weekday_count.most_common(1)[0][0] if weekday_count else None,
        'lessons': {
            'held': sum(1 for x in held if x.status in ('confirmed', 'completed')),
            'hours': sum(x.hours for x in held if x.status in ('confirmed', 'completed')),
            'no_show': sum(1 for x in held if x.status == 'no_show'),
            'cancelled': sum(1 for x in held if x.status == 'cancelled'),
            'paid': sources['lessons'], 'paid_count': len(lessons_paid),
            'coaches': coach_hours.most_common(4),
        },
        'top_products': [(n, q, v) for n, (q, v) in top_products],
        'members': members, 'gifts': gifts, 'held': money_held,
        'open_debt': open_debt, 'open_debt_count': sum(1 for d in debts if (d.amount or 0) > (d.paid_amount or 0)),
        'generated': datetime.now(),
    }


# ===========================================================================
# PDF
# ===========================================================================
def iqd(v):
    return f'{int(round(v or 0)):,} IQD'


def _compact(v):
    v = int(round(v or 0))
    if v >= 1_000_000:
        return f'{v / 1_000_000:.1f}M'.replace('.0M', 'M')
    if v >= 10_000:
        return f'{v // 1000:,}K'
    return f'{v:,}'


def _nice_max(v):
    """Round the axis top up so its quarters are clean numbers (1.2M -> 300K steps)."""
    if v <= 0:
        return 1
    exp = 10 ** (len(str(int(v))) - 1)
    for m in (1, 1.2, 1.6, 2, 2.4, 3, 4, 6, 8, 10):
        if v <= m * exp:
            return m * exp
    return 10 * exp


WEEKDAYS = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def build_pdf(data):
    from fpdf import FPDF

    class Report(FPDF):
        def footer(self):
            self.set_y(-12)
            self.set_font('jost', '', 7.5)
            self.set_text_color(*TAUPE)
            self.cell(0, 5, f'{data["site"]} · Monthly report · {data["label"]} · generated '
                            f'{format_clock(data["generated"], "%d %b %Y", plain=True)}', align='L')
            self.cell(0, 5, f'{self.page_no()} / {{nb}}', align='R')

    pdf = Report(format='A4', unit='mm')
    pdf.set_auto_page_break(True, margin=16)
    pdf.set_margins(16, 16, 16)
    pdf.add_font('jost', '', os.path.join(FONT_DIR, 'Jost-Regular.ttf'))
    pdf.add_font('jost', 'B', os.path.join(FONT_DIR, 'Jost-Medium.ttf'))
    pdf.add_font('plexar', '', os.path.join(FONT_DIR, 'PlexArabic-Regular.ttf'))
    pdf.add_font('plexar', 'B', os.path.join(FONT_DIR, 'PlexArabic-Medium.ttf'))
    pdf.set_fallback_fonts(['plexar'])          # Arabic / Kurdish court, product and coach names
    try:
        pdf.set_text_shaping(True)              # joins Arabic letters (needs uharfbuzz)
    except Exception:
        pass
    pdf.set_title(f'{data["site"]} monthly report {data["label"]}')
    pdf.set_author(data['site'])
    pdf.add_page()
    W = pdf.w - pdf.l_margin - pdf.r_margin
    X0 = pdf.l_margin

    def text(size, color=ESPRESSO, bold=False):
        pdf.set_font('jost', 'B' if bold else '', size)
        pdf.set_text_color(*color)

    # ---- Header ----
    pdf.set_fill_color(*ESPRESSO)
    pdf.rect(0, 0, pdf.w, 34, 'F')
    pdf.image(io.BytesIO(logo_svg('#%02X%02X%02X' % KUMMEL).encode()), x=X0 + pdf.c_margin, y=8.5, h=6)
    pdf.set_xy(X0, 15)
    text(22, IVORY)
    pdf.cell(W, 11, f'Monthly report · {data["label"]}', new_x='LMARGIN', new_y='NEXT')
    pdf.set_y(42)

    # ---- KPI tiles ----
    def delta_line(pct, prev_text):
        if pct is None:
            return (TAUPE, f'No figures for {data["prev_label"]}')
        sign = '+' if pct >= 0 else '−'
        return (GOOD if pct >= 0 else BAD, f'{sign}{abs(pct):.0f}% vs {prev_text}')

    tiles = [
        ('Revenue', iqd(data['revenue']), delta_line(data['revenue_change'], data['prev_label'][:3])),
        ('Net profit', iqd(data['profit']), (TAUPE, f'after {iqd(data["expenses"])} expenses')),
        ('Court bookings', f'{data["bookings"]:,}', delta_line(data['bookings_change'], data['prev_label'][:3])),
        ('Court occupancy', f'{data["occupancy"]:.0f}%', (TAUPE, f'{data["court_hours"]:,} hours played')),
    ]
    gap = 4
    tw = (W - gap * 3) / 4
    y = pdf.get_y()
    for i, (label, value, (dcol, dtext)) in enumerate(tiles):
        x = X0 + i * (tw + gap)
        pdf.set_fill_color(*IVORY)
        pdf.rect(x, y, tw, 25, 'F')
        pdf.set_xy(x + 4, y + 3.5)
        text(7.5, TAUPE, True)
        pdf.cell(tw - 8, 4, label.upper())
        pdf.set_xy(x + 4, y + 9)
        text(12.5 if len(value) > 14 else 15, ESPRESSO)
        pdf.cell(tw - 8, 7, value)
        pdf.set_xy(x + 4, y + 18)
        text(7.5, dcol)
        pdf.cell(tw - 8, 4, dtext)
    pdf.set_y(y + 25 + 9)

    # ---- Daily revenue chart (one series: no legend, best day labelled) ----
    def section(title, sub=None):
        if pdf.get_y() > pdf.h - 50:
            pdf.add_page()
        text(11.5, ESPRESSO, True)
        pdf.cell(W, 6, title, new_x='LMARGIN', new_y='NEXT')
        if sub:
            text(8, TAUPE)
            pdf.cell(W, 4.5, sub, new_x='LMARGIN', new_y='NEXT')
        pdf.ln(2)

    section('Revenue per day', 'Court bookings, till bills, online orders and paid sessions, in IQD')
    daily = data['daily']
    top = _nice_max(max((v for _d, v in daily), default=0))
    ch_x, ch_y, ch_w, ch_h = X0 + 12, pdf.get_y() + 4, W - 12, 52
    base = ch_y + ch_h
    pdf.set_line_width(0.2)
    for i in range(5):                                   # recessive grid + clean ticks
        gy = base - ch_h * i / 4
        pdf.set_draw_color(*(SAND if i == 0 else GRID))
        pdf.line(ch_x, gy, ch_x + ch_w, gy)
        text(6.5, TAUPE)
        pdf.set_xy(X0 - 2, gy - 2)
        pdf.cell(13, 4, _compact(top * i / 4), align='R')
    slot = ch_w / max(1, len(daily))
    bw = min(slot - 0.6, 6.3)                            # ~2px surface gap, bar capped at ~24px
    best = max(range(len(daily)), key=lambda i: daily[i][1]) if daily else None
    pdf.set_fill_color(*ESPRESSO)
    for i, (d, v) in enumerate(daily):
        bx = ch_x + i * slot + (slot - bw) / 2
        if v > 0:
            bh = max(0.6, ch_h * v / top)
            r = min(1.0, bw / 2, bh)
            pdf.rect(bx, base - bh, bw, bh, 'F', round_corners=('TOP_LEFT', 'TOP_RIGHT'), corner_radius=r)
        if d.day == 1 or d.day % 5 == 0 or i == len(daily) - 1:
            text(6.5, TAUPE)
            pdf.set_xy(bx - 3, base + 1)
            pdf.cell(bw + 6, 4, str(d.day), align='C')
    if best is not None and daily[best][1] > 0:
        d, v = daily[best]
        bx = ch_x + best * slot + slot / 2
        bh = ch_h * v / top
        label = f'Best day · {d:%a} {d.day} · {_compact(v)}'
        text(7, ESPRESSO, True)
        lw = pdf.get_string_width(label) + 2
        lx = min(max(bx - lw / 2, ch_x), ch_x + ch_w - lw)
        pdf.set_xy(lx, max(ch_y - 5, base - bh - 5))
        pdf.cell(lw, 4, label, align='C')
    pdf.set_y(base + 9)

    # ---- Two-column tables ----
    def table(x, w, title, rows, total=None):
        """rows: [(label, value)]; draws at the current y in a column, returns bottom y."""
        y = pdf.get_y()
        pdf.set_xy(x, y)
        text(9.5, ESPRESSO, True)
        pdf.cell(w, 6, title)
        y += 7.5
        pdf.set_draw_color(*SAND)
        pdf.set_line_width(0.2)
        for label, value in rows or [('Nothing this month', '')]:
            pdf.set_xy(x, y)
            text(8.5, ESPRESSO if value != '' else TAUPE)
            pdf.cell(w * 0.62, 5.5, str(label)[:48])
            pdf.cell(w * 0.38, 5.5, str(value), align='R')
            y += 5.5
            pdf.line(x, y, x + w, y)
        if total:
            pdf.set_xy(x, y + 0.5)
            text(8.5, ESPRESSO, True)
            pdf.cell(w * 0.62, 6, total[0])
            pdf.cell(w * 0.38, 6, total[1], align='R')
            y += 6.5
        return y

    col_w = (W - 8) / 2
    left, right = X0, X0 + col_w + 8

    def row_pair(lt, lrows, ltotal, rt, rrows, rtotal):
        lines = max(len(lrows or [1]) + (1 if ltotal else 0), len(rrows or [1]) + (1 if rtotal else 0))
        if pdf.get_y() + 10 + lines * 5.8 > pdf.h - 18:
            pdf.add_page()
        y = pdf.get_y()
        y1 = table(left, col_w, lt, lrows, ltotal)
        pdf.set_y(y)
        y2 = table(right, col_w, rt, rrows, rtotal)
        pdf.set_y(max(y1, y2) + 8)

    src = data['sources']
    prev = data['prev_sources']

    def vs(now, before):
        if not before:
            return iqd(now)
        pct = (now - before) / abs(before) * 100
        return f'{iqd(now)}  ({"+" if pct >= 0 else "−"}{abs(pct):.0f}%)'

    row_pair('Revenue by source',
             [('Court bookings', vs(src['bookings'], prev['bookings'])), ('Till (lounge, court time, shop)', vs(src['pos'], prev['pos'])),
              ('Online store', vs(src['store'], prev['store'])), ('Coach sessions', vs(src['lessons'], prev['lessons'])),
              ('Membership card fees', vs(src['cards'], prev['cards']))],
             ('Total', iqd(data['revenue'])),
             'How guests paid at the till',
             [('Cash', iqd(data['methods']['cash'])), ('Card', iqd(data['methods']['card'])),
              ('Membership card credit', iqd(data['methods']['credit'])), ('Gift cards', iqd(data['methods']['gift'])),
              ('On account (debt)', iqd(data['methods']['debt'])),
              ('Refunds given', iqd(data['refunds']))],
             (f'{data["bills"]:,} bills', ''))

    row_pair('Expenses',
             [(n, iqd(v)) for n, v in data['expense_categories']],
             ('Total', iqd(data['expenses'])),
             'Profit',
             [('Revenue', iqd(data['revenue'])), ('Expenses', '−' + iqd(data['expenses'])),
              (f'Profit in {data["prev_label"]}', iqd(data['prev_profit']))],
             ('Net profit', iqd(data['profit'])))

    hours = ', '.join(format_hour(h, plain=True) for h, _n in data['busy_hours']) or '—'
    row_pair('Courts',
             [(c['name'], f'{c["bookings"]} bookings · {c["hours"]} h') for c in data['courts']],
             ('Busiest hours', hours),
             'Shop: best sellers at the till',
             [(f'{n} × {q}', iqd(v)) for n, q, v in data['top_products']], None)

    ls = data['lessons']
    m = data['members']
    row_pair('Coach sessions',
             [('Sessions given', f'{ls["held"]} · {ls["hours"]} h'), ('No-shows / cancelled', f'{ls["no_show"]} / {ls["cancelled"]}')]
             + [(f'  {n}', f'{h} h') for n, h in ls['coaches']],
             ('Session money received', iqd(ls['paid'])),
             'Membership cards',
             [('New cards sold', f'{m["sold"]}'), ('Renewals', f'{m["renewed"]}'),
              ('Money in (sales and top-ups)', iqd(m['money_in'])), ('Credit spent by members', iqd(m['credit_spent'])),
              ('Credit still on cards today', iqd(m['outstanding']))],
             ('Members', f'{m["total"]:,}'))

    gf, held = data['gifts'], data['held']
    gift_rows = [('Gift cards sold', f'{gf["sold"]}'),
                 ('Money in (cash / card)', f'{iqd(gf["cash"])} / {iqd(gf["card"])}')]
    if gf['refunded']:
        gift_rows.append((f'Given back on {gf["refunded_count"]} cancelled', '−' + iqd(gf['refunded'])))
    gift_rows += [('Paid bills at the till', iqd(gf['used_till'])),
                  ('Paid online (bookings, store)', iqd(gf.get('used_online', 0))), ('Used at the counter', iqd(gf['used_counter'])),
                  ('Moved onto member cards', iqd(gf['to_cards']))]
    if gf['expired_unused']:
        gift_rows.append(('Expired unused', iqd(gf['expired_unused'])))
    row_pair('Gift cards', gift_rows, ('Net money in', iqd(gf['net_in'])),
             'Money held for guests today',
             [('Credit on membership cards', iqd(held['cards'])), ('Left on gift cards (not expired)', iqd(held['gifts']))],
             ('Owed in play and drinks', iqd(held['cards'] + held['gifts'])))

    notes = []
    if data['busy_weekday'] is not None:
        notes.append(f'Busiest day of the week: {WEEKDAYS[data["busy_weekday"]]}.')
    if data['open_debt']:
        notes.append(f'Open debts today: {iqd(data["open_debt"])} across {data["open_debt_count"]} people (see Reports, Debts).')
    if m['outstanding'] or held['gifts']:
        notes.append('Credit on membership cards and value left on gift cards is money already received; '
                     'it becomes revenue when it is spent.')
    if notes:
        if pdf.get_y() > pdf.h - 40:
            pdf.add_page()
        pdf.set_fill_color(*IVORY)
        y = pdf.get_y()
        h = 6 + 5 * len(notes)
        pdf.rect(X0, y, W, h, 'F')
        pdf.set_xy(X0 + 4, y + 3)
        text(8.5, ESPRESSO)
        for n in notes:
            pdf.set_x(X0 + 4)
            pdf.cell(W - 8, 5, n, new_x='LMARGIN', new_y='NEXT')
    return bytes(pdf.output())


def filename(data):
    return f'{data["site"].lower().replace(" ", "-")}-report-{data["year"]}-{data["month"]:02d}.pdf'


# ===========================================================================
# Email
# ===========================================================================
def smtp_config():
    host = os.getenv('SMTP_HOST', '').strip()
    return {
        'host': host,
        'port': int(os.getenv('SMTP_PORT') or (465 if os.getenv('SMTP_SSL', '').lower() in ('1', 'true', 'yes') else 587)),
        'user': os.getenv('SMTP_USER', '').strip(),
        'password': os.getenv('SMTP_PASSWORD', ''),
        'sender': os.getenv('SMTP_FROM', '').strip() or os.getenv('SMTP_USER', '').strip(),
        'ssl': os.getenv('SMTP_SSL', '').lower() in ('1', 'true', 'yes'),
    } if host else None


def recipients(settings):
    raw = (settings.report_emails or '') if settings else ''
    out = []
    for part in raw.replace(';', ',').replace('\n', ',').split(','):
        p = part.strip()
        if p and '@' in p and ' ' not in p and p not in out:
            out.append(p)
    return out


class ReportError(RuntimeError):
    pass


def send(year, month, to):
    cfg = smtp_config()
    if not cfg:
        raise ReportError('Email is not set up on the server (SMTP_HOST in .env).')
    if not to:
        raise ReportError('Add at least one email address for the report.')
    data = collect(year, month)
    pdf = build_pdf(data)
    msg = EmailMessage()
    msg['Subject'] = f'{data["site"]} · Monthly report · {data["label"]}'
    msg['From'] = formataddr((data['site'], cfg['sender']))
    msg['To'] = ', '.join(to)
    msg['Message-ID'] = make_msgid(domain=(cfg['sender'].split('@')[-1] or None))
    change = data['revenue_change']
    trend = '' if change is None else f' ({"up" if change >= 0 else "down"} {abs(change):.0f}% on {data["prev_label"]})'
    msg.set_content(
        f'Your report for {data["label"]} is attached.\n\n'
        f'Revenue: {iqd(data["revenue"])}{trend}\n'
        f'Expenses: {iqd(data["expenses"])}\n'
        f'Net profit: {iqd(data["profit"])}\n'
        f'Court bookings: {data["bookings"]:,} ({data["occupancy"]:.0f}% of court time)\n'
        f'Coach sessions: {data["lessons"]["held"]}\n\n'
        f'This email is sent automatically on the 1st of each month. Turn it off in Admin, Settings, Monthly report.\n')
    msg.add_attachment(pdf, maintype='application', subtype='pdf', filename=filename(data))
    ctx = ssl.create_default_context()
    try:
        if cfg['ssl']:
            server = smtplib.SMTP_SSL(cfg['host'], cfg['port'], context=ctx, timeout=30)
        else:
            server = smtplib.SMTP(cfg['host'], cfg['port'], timeout=30)
            server.ehlo()
            if server.has_extn('starttls'):
                server.starttls(context=ctx)
                server.ehlo()
        with server:
            if cfg['user']:
                server.login(cfg['user'], cfg['password'])
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise ReportError(f'Could not send the email: {exc}') from exc
    return data


def run_scheduled(app, now=None):
    """Send last month's report once, from SEND_FROM_HOUR on any day of the new month.

    Safe with several workers: the month is claimed with a conditional UPDATE before
    sending and released again if sending fails, so it is retried next hour.
    """
    from app.models.settings import Settings
    now = now or datetime.now()
    with app.app_context():
        try:
            s = Settings.query.first()
            if not s or not s.monthly_report_on or now.hour < SEND_FROM_HOUR:
                return None
            to = recipients(s)
            if not to or not smtp_config():
                return None
            y, m = previous_month(now.date())
            key = f'{y}-{m:02d}'
            if s.monthly_report_last == key:
                return None
            old = s.monthly_report_last
            table = Settings.__table__
            claimed = db.session.execute(
                table.update().where(table.c.id == s.id)
                .where((table.c.monthly_report_last.is_(None)) | (table.c.monthly_report_last != key))
                .values(monthly_report_last=key)).rowcount
            db.session.commit()
            if claimed != 1:
                return None
            try:
                send(y, m, to)
                print(f'Monthly report {key} sent to {len(to)} address(es).')
                return key
            except Exception as exc:
                db.session.rollback()
                db.session.execute(table.update().where(table.c.id == s.id).values(monthly_report_last=old))
                db.session.commit()
                print(f'Monthly report {key} not sent: {exc}')
                return None
        except Exception as exc:
            db.session.rollback()
            print('Monthly report job error:', exc)
            return None
        finally:
            db.session.remove()
