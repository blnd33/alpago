"""What each coach earned in a month, and what the club still owes them.

A coach's pay rule is set on their session settings page:
  percent  - that share of the session money actually collected in the month
  hourly   - a fixed amount for every hour taught (sessions done, or confirmed and already started)
Payouts are recorded as expenses (category "coach_pay", reference "coach:<id>:<YYYY-MM>"), so they
appear in the money reports and the expenses page like any other cost.
"""
from datetime import date, datetime

from app import db
from app.models.coach import Coach
from app.models.coach_lesson import CoachLesson
from app.models.expense import Expense

CATEGORY = 'coach_pay'


def month_bounds(ym):
    """'2026-12' -> (date(2026,12,1), date(2027,1,1)); bad input -> this month."""
    try:
        y, m = (int(x) for x in (ym or '').split('-'))
        start = date(y, m, 1)
    except (ValueError, TypeError):
        t = date.today()
        start = date(t.year, t.month, 1)
    end = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return start, end


def ref(coach_id, start):
    return f'coach:{coach_id}:{start:%Y-%m}'


def pay_for(coach, collected, hours):
    rate = int(coach.pay_rate or 0)
    if coach.pay_mode == 'percent' and 0 < rate <= 100:
        return round(collected * rate / 100)
    if coach.pay_mode == 'hourly' and rate > 0:
        return rate * hours
    return None


def summary(ym=None, now=None):
    start, end = month_bounds(ym)
    now = now or datetime.now()
    rows = CoachLesson.query.filter(CoachLesson.day >= start, CoachLesson.day < end).all()
    by_coach = {}
    for x in rows:
        by_coach.setdefault(x.coach_id, []).append(x)
    paid_out = {}
    for e in Expense.query.filter(Expense.category == CATEGORY, Expense.reference_number.like(f'coach:%:{start:%Y-%m}')).all():
        try:
            cid = int(e.reference_number.split(':')[1])
        except (IndexError, ValueError):
            continue
        paid_out.setdefault(cid, []).append(e)
    coaches = Coach.query.order_by(Coach.id).all()
    out = []
    for c in coaches:
        lessons = by_coach.get(c.id, [])
        if not lessons and not c.is_active and c.id not in paid_out:
            continue
        taught = [x for x in lessons if x.status == 'completed' or (x.status == 'confirmed' and x.start_at <= now)]
        hours = sum(x.hours or 1 for x in taught)
        collected = sum(x.paid_amount or 0 for x in lessons if x.status != 'cancelled')
        unpaid = sum(max(0, (x.price or 0) - (x.paid_amount or 0)) for x in taught)
        pay = pay_for(c, collected, hours)
        out_list = paid_out.get(c.id, [])
        done = sum(e.amount or 0 for e in out_list)
        out.append({
            'coach': c, 'sessions': len(taught), 'hours': hours,
            'no_shows': sum(1 for x in lessons if x.status == 'no_show'),
            'upcoming': sum(1 for x in lessons if x.is_active and x.start_at > now),
            'collected': collected, 'unpaid': unpaid, 'pay': pay,
            'club': (collected - pay) if pay is not None else None,
            'paid_out': done, 'payouts': out_list,
            'owed': max(0, pay - done) if pay is not None else None,
        })
    totals = {k: sum((r[k] or 0) for r in out) for k in ('sessions', 'hours', 'collected', 'unpaid', 'paid_out', 'owed')}
    totals['pay'] = sum(r['pay'] for r in out if r['pay'] is not None)
    totals['club'] = sum(r['club'] for r in out if r['club'] is not None)
    return start, out, totals


def record_payout(coach, start, amount, method, user_id=None, note=None):
    e = Expense(date=date.today(), category=CATEGORY, amount=int(amount), payment_method=method if method in ('cash', 'card') else 'cash',
                description=f'Coach pay · {coach.name} · {start:%B %Y}' + (f' · {note}' if note else ''),
                reference_number=ref(coach.id, start), created_by=user_id)
    db.session.add(e)
    db.session.commit()
    return e
