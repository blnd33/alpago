"""Numbers for the owner's live phone dashboard (/admin/owner).

snapshot() returns one JSON-ready dict:
- today:   money so far in the current venue day, against the same weekday last
           week at the same time, by source and payment method, plus money still
           on open bills and court bookings later tonight
- curve:   money through the day, hour by hour, today vs last week
- feed:    the latest payments and bookings
- courts:  what every court is doing right now
- heat:    how full the courts are by weekday x hour over the last 4 weeks
- top:     best sellers at the till over the last 7 days, with their category
- week:    this week (Mon to today) against the same days last week

Money follows the Reports page: court bookings count on their day (at their start
hour), till bills when they are paid, online orders when placed, lessons when paid.
Card sales and top-ups are not revenue until the credit is spent.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

from app import db
from app.utils.formatting import format_clock

HEAT_WEEKS = 4
# Category names that mean "drinks" (en / ar / ku). Whole words only, so "Steak" is not "tea".
DRINK_RE = re.compile(r'(?<!\w)(drinks?|beverages?|coffee|juices?|teas?|smoothies?|shakes?|'
                      r'مشروب|مشروبات|عصير|عصائر|قهوة|شاي|خواردنەوە|ڤەخوارن|ڤەخوارنەوە|vexwarin)(?!\w)', re.IGNORECASE)


def _settings():
    from app.models.settings import Settings
    return Settings.query.first() or Settings()


def venue_day(now, s):
    """The venue day `now` belongs to (00:00-closing counts as the night before)."""
    from app.utils.hours import is_after_midnight_hour
    return (now - timedelta(days=1)).date() if is_after_midnight_hour(now.hour, s) else now.date()


def _window(day, s):
    from app.services.slots import slot_start
    from app.utils.hours import venue_hours
    hours = venue_hours(s)
    start = slot_start(day, hours[0], s)
    return hours, start, start + timedelta(hours=len(hours))


def _booking_start(b):
    return datetime.combine(b.date, b.start_time)


def _pos_time(sess):
    return sess.end_time or sess.created_at


def _money_events(day, s, until=None):
    """Every money event of a venue day as (when, source, amount, method, label, detail)."""
    from app.models.booking import Booking
    from app.models.coach_lesson import CoachLesson
    from app.models.order import Order
    from app.models.pos_session import POSSession
    from app.utils.hours import venue_day_filter

    hours, start, end = _window(day, s)
    until = min(end, until) if until else end
    events = []
    for b in Booking.query.filter(venue_day_filter(Booking, day, s), Booking.status.in_(['confirmed', 'completed'])).all():
        when = _booking_start(b)
        events.append((when, 'courts', float(b.final_price or 0), None, b.stadium.name if b.stadium else '', b.customer_name))
    sessions = POSSession.query.filter(POSSession.status == 'paid',
                                       db.or_(db.and_(POSSession.end_time >= start, POSSession.end_time < end),
                                              db.and_(POSSession.end_time.is_(None), POSSession.created_at >= start,
                                                      POSSession.created_at < end))).all()
    for sess in sessions:
        parts = sess.payment_breakdown() or {}
        method = max(parts, key=parts.get) if len(parts) == 1 else ('split' if parts else 'cash')
        events.append((_pos_time(sess), 'till', float(sess.get_net_total()), method, sess.session_type,
                       sess.get_location_name() if sess.session_type in ('stadium', 'table', 'gaming') else '',
                       parts))
    for o in Order.query.filter(Order.created_at >= start, Order.created_at < end,
                                Order.status.in_(['confirmed', 'completed', 'delivered'])).all():
        events.append((o.created_at, 'store', float(o.total_price or 0), None, 'order', o.customer_name))
    for x in CoachLesson.query.filter(CoachLesson.paid_at >= start, CoachLesson.paid_at < end, CoachLesson.paid_amount > 0).all():
        events.append((x.paid_at, 'lessons', float(x.paid_amount or 0), x.paid_method, x.coach.name, x.player_name))
    from app.services.membership_service import card_fee_rows
    for tx, fee in card_fee_rows(start, end - timedelta(microseconds=1)):
        events.append((tx.created_at, 'cards', float(fee), tx.method, tx.kind, tx.member.name if tx.member else ''))
    # normalise to 7-tuples
    out = [e if len(e) == 7 else e + (None,) for e in events]
    return hours, start, end, until, out


def _sum(events, until):
    return sum(e[2] for e in events if e[0] <= until)


def _today_block(now, s):
    day = venue_day(now, s)
    hours, start, end, until, ev = _money_events(day, s, until=now)
    prev_day = day - timedelta(days=7)
    _h, pstart, pend, _u, pev = _money_events(prev_day, s)
    prev_until = now - timedelta(days=7)

    so_far = [e for e in ev if e[0] <= now]
    later = [e for e in ev if e[0] > now]
    by_source = Counter()
    methods = Counter()
    for when, src, amount, method, *_rest in so_far:
        by_source[src] += amount
        parts = _rest[-1]
        if src == 'till' and parts:
            for k, v in parts.items():
                methods[k] += v
        elif method:
            methods[method] += amount
    total = sum(by_source.values())
    prev_same_time = _sum(pev, prev_until)
    prev_full = _sum(pev, pend)

    # Money still on open bills (tables, courts and gaming being played now)
    from app.models.pos_session import POSSession
    open_total, open_count = 0.0, 0
    try:
        from app.routes.pos import compute_play_time_and_price
        for sess in POSSession.query.filter_by(status='active').all():
            _m, play = compute_play_time_and_price(sess, s)
            discounts = (sess.auto_discount or 0) + (sess.manual_discount or 0) + (sess.member_discount or 0)
            open_total += max(0.0, (play or 0) + sess.get_orders_total() - discounts)
            open_count += 1
    except Exception:
        db.session.rollback()

    # Cumulative money hour by hour (index i = end of hour i)
    def curve(events, base_start, cutoff):
        pts, run = [], 0.0
        evs = sorted(events, key=lambda e: e[0])
        j = 0
        for i in range(len(hours)):
            edge = base_start + timedelta(hours=i + 1)
            if cutoff and edge - timedelta(hours=1) > cutoff:
                pts.append(None)
                continue
            while j < len(evs) and evs[j][0] < edge:
                run += evs[j][2]
                j += 1
            pts.append(round(run))
        return pts

    return day, {
        'day': day.isoformat(), 'weekday': day.weekday(),
        'total': round(total), 'prev_same_time': round(prev_same_time), 'prev_full': round(prev_full),
        'change': None if not prev_same_time else round((total - prev_same_time) / prev_same_time * 100),
        'sources': {k: round(by_source.get(k, 0)) for k in ('courts', 'till', 'store', 'lessons', 'cards')},
        'methods': {k: round(methods.get(k, 0)) for k in ('cash', 'card', 'credit', 'gift', 'debt')},
        'later_tonight': round(sum(e[2] for e in later)), 'later_count': len(later),
        'open_total': round(open_total), 'open_count': open_count,
        'bills': sum(1 for e in so_far if e[1] == 'till'),
    }, {
        'hours': hours,
        'today': curve(ev, start, now),
        'last_week': curve(pev, pstart, None),
        'now_index': next((i for i, h in enumerate(hours) if start + timedelta(hours=i) <= now < start + timedelta(hours=i + 1)), None),
    }, so_far


def _feed(so_far, limit=8):
    rows = []
    for when, src, amount, method, kind, detail, _parts in sorted(so_far, key=lambda e: e[0], reverse=True)[:limit]:
        rows.append({'time': format_clock(when), 'source': src, 'amount': round(amount), 'method': method,
                     'kind': kind, 'detail': detail or ''})
    return rows


def _courts(now, s):
    from app.models.booking import Booking
    from app.models.court_block import CourtBlock
    from app.models.pos_session import POSSession
    from app.models.stadium import Stadium

    courts = Stadium.query.filter_by(is_active=True).order_by(Stadium.sort_order, Stadium.id).all()
    playing = {x.stadium_id: x for x in POSSession.query.filter_by(status='active', session_type='stadium').all()}
    bookings = Booking.query.filter(Booking.date.in_([now.date() - timedelta(days=1), now.date(), now.date() + timedelta(days=1)]),
                                    Booking.status.in_(['pending', 'confirmed', 'completed'])).all()
    blocks = CourtBlock.query.filter(CourtBlock.start_at <= now + timedelta(hours=12), CourtBlock.end_at > now).all()
    out = []
    for c in courts:
        row = {'id': c.id, 'name': c.name, 'state': 'free', 'who': '', 'until': None, 'since': None, 'next': None}
        mine = sorted([b for b in bookings if b.stadium_id == c.id], key=_booking_start)
        current = next((b for b in mine if _booking_start(b) <= now < _booking_start(b) + timedelta(hours=b.duration_hours or 1)), None)
        block = next((k for k in blocks if (k.stadium_id in (None, c.id)) and k.start_at <= now < k.end_at), None)
        sess = playing.get(c.id)
        if sess:
            row.update(state='playing', who=sess.customer_name or (current.customer_name if current else ''),
                       since=format_clock(sess.start_time) if sess.start_time else None,
                       minutes=int((now - sess.start_time).total_seconds() // 60) if sess.start_time else 0)
            if current:
                row['until'] = format_clock(_booking_start(current) + timedelta(hours=current.duration_hours or 1))
        elif current:
            row.update(state='booked', who=current.customer_name,
                       until=format_clock(_booking_start(current) + timedelta(hours=current.duration_hours or 1)))
        elif block is not None:
            lesson = getattr(block, 'lesson', None)
            row.update(state='lesson' if lesson else 'closed',
                       who=(f'{lesson.coach.name} · {lesson.player_name}' if lesson else (block.reason or '')),
                       until=format_clock(block.end_at))
        nxt = next((b for b in mine if _booking_start(b) > now and b.status != 'pending'), None)
        nxt_block = min((k for k in blocks if k.stadium_id == c.id and k.start_at > now), key=lambda k: k.start_at, default=None)
        candidates = [(_booking_start(nxt), nxt.customer_name)] if nxt else []
        if nxt_block is not None:
            candidates.append((nxt_block.start_at, 'lesson' if getattr(nxt_block, 'lesson', None) else 'closed'))
        if candidates:
            when, who = min(candidates, key=lambda x: x[0])
            if when - now < timedelta(hours=12):
                row['next'] = {'time': format_clock(when), 'who': who}
        out.append(row)
    tables = POSSession.query.filter(POSSession.status == 'active', POSSession.session_type == 'table').count()
    return out, tables


def _heat(today, s):
    """Share of court time booked, by weekday x venue hour, over the last HEAT_WEEKS weeks."""
    from app.models.booking import Booking
    from app.models.coach_lesson import CoachLesson
    from app.models.stadium import Stadium
    from app.utils.hours import venue_hours, is_after_midnight_hour

    hours = venue_hours(s)
    first = today - timedelta(days=7 * HEAT_WEEKS)
    courts = max(1, Stadium.query.filter_by(is_active=True).count())
    used = defaultdict(float)
    rows = Booking.query.filter(Booking.date >= first, Booking.date < today + timedelta(days=1),
                                Booking.status.in_(['confirmed', 'completed'])).all()

    def add(cal_day, hour, n_hours):
        for i in range(max(1, n_hours)):
            h = (hour + i) % 24
            d = cal_day + timedelta(days=(hour + i) // 24)
            vday = d - timedelta(days=1) if is_after_midnight_hour(h, s) else d
            if first <= vday < today:
                used[(vday.weekday(), h)] += 1
    for b in rows:
        add(b.date, b.start_time.hour, int(b.duration_hours or 1))
    for x in CoachLesson.query.filter(CoachLesson.day >= first, CoachLesson.day < today,
                                      CoachLesson.status.in_(['confirmed', 'completed'])).all():
        add(x.start_at.date(), x.start_at.hour, x.hours)
    days_per_weekday = Counter((first + timedelta(days=i)).weekday() for i in range((today - first).days))
    grid = []
    best = (0, None, None)
    for wd in range(7):
        row = []
        for h in hours:
            cap = days_per_weekday.get(wd, 0) * courts
            pct = round(used.get((wd, h), 0) / cap * 100) if cap else 0
            pct = min(100, pct)
            row.append(pct)
            if pct > best[0]:
                best = (pct, wd, h)
        grid.append(row)
    return {'hours': hours, 'grid': grid, 'weeks': HEAT_WEEKS,
            'best': {'pct': best[0], 'weekday': best[1], 'hour': best[2]} if best[1] is not None else None}


def _top(now, lang):
    from app.models.pos_order import POSOrder, POSOrderItem
    from app.models.pos_session import POSSession
    since = now - timedelta(days=7)
    items = (db.session.query(POSOrderItem)
             .join(POSOrder, POSOrderItem.order_id == POSOrder.id)
             .join(POSSession, POSOrder.session_id == POSSession.id)
             .filter(POSSession.status == 'paid', POSSession.created_at >= since).all())
    agg = defaultdict(lambda: {'qty': 0, 'money': 0.0})
    cats = {}
    for it in items:
        p = it.product
        if not p:
            continue
        key = p.id
        agg[key]['name'] = p.get_name(lang)
        agg[key]['qty'] += it.quantity or 0
        agg[key]['money'] += (it.quantity or 0) * (it.price or 0)
        cat = getattr(p, 'category', None)
        if cat is not None:
            agg[key]['cat'] = cat.id
            names = ' '.join(filter(None, [cat.name_en, cat.name_ar, cat.name_ku])).lower()
            cats[cat.id] = {'id': cat.id, 'name': cat.get_name(lang), 'drink': bool(DRINK_RE.search(names))}
    rows = sorted(agg.values(), key=lambda r: (-r['qty'], -r['money']))
    return {'items': [{'name': r['name'], 'qty': r['qty'], 'money': round(r['money']), 'cat': r.get('cat')} for r in rows[:30]],
            'categories': sorted(cats.values(), key=lambda c: (not c['drink'], c['name']))}


def _week(today, now):
    from app.services.monthly_report import _money_totals
    from app.models.coach_lesson import CoachLesson
    monday = today - timedelta(days=today.weekday())
    last_monday = monday - timedelta(days=7)
    n = today.weekday() + 1                       # days of this week so far, today included

    def span(first, last):
        start, end = datetime.combine(first, datetime.min.time()), datetime.combine(last, datetime.max.time())
        sources, daily, bookings, sessions, lessons = _money_totals(first, last, start, end)
        return {
            'daily': [round(daily.get(first + timedelta(days=i), 0)) for i in range((last - first).days + 1)],
            'revenue': round(sum(sources.values())),
            'bookings': len(bookings),
            'court_hours': sum(b.duration_hours or 0 for b in bookings),
            'bills': len(sessions),
            'avg_bill': round(sum(x.get_net_total() for x in sessions) / len(sessions)) if sessions else 0,
            'lessons': CoachLesson.query.filter(CoachLesson.day >= first, CoachLesson.day <= last,
                                                CoachLesson.status.in_(['confirmed', 'completed'])).count(),
        }
    this = span(monday, today)
    last_same = span(last_monday, last_monday + timedelta(days=n - 1))
    last_full = span(last_monday, monday - timedelta(days=1))
    this['daily'] += [None] * (7 - len(this['daily']))
    return {'this': this, 'last_same': last_same, 'last_daily': last_full['daily'], 'last_total': last_full['revenue'],
            'days_so_far': n, 'monday': monday.isoformat()}


def snapshot(now=None, lang='en'):
    now = now or datetime.now()
    s = _settings()
    day, today, curve, so_far = _today_block(now, s)
    courts, tables = _courts(now, s)
    week = _week(day, now)
    # Today counts "so far" on both sides, so the week compares like with like.
    i = week['days_so_far'] - 1
    week['this']['revenue'] += today['total'] - (week['this']['daily'][i] or 0)
    week['this']['daily'][i] = today['total']
    week['last_same']['revenue'] += today['prev_same_time'] - (week['last_same']['daily'][i] or 0)
    return {
        'now': format_clock(now), 'updated': now.isoformat(timespec='seconds'),
        'today': today, 'curve': curve, 'feed': _feed(so_far),
        'courts': courts, 'tables_open': tables,
        'heat': _heat(day, s), 'top': _top(now, lang), 'week': week,
    }
