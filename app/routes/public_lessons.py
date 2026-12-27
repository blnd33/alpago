"""Public coach lessons: pick a coach and a time, follow the request, and each
coach's private schedule link (/coach/<token>).

Endpoints live on the public blueprint as public.coach* and public.lesson*, so
the Training module switch turns all of them off together.
"""
from datetime import date, datetime, timedelta

from flask import render_template, request, redirect, url_for, flash, jsonify, abort, make_response

from app import db
from app.models.coach import Coach
from app.models.coach_lesson import CoachLesson
from app.routes.public_ops import public_bp, _day
from app.services import lesson_service as ls
from app.utils.hours import venue_hours
from app.utils.rate_limit import rate_limit
from app.utils.formatting import format_clock

GUEST_CANCEL_HOURS = 3     # guests can cancel online until this many hours before the lesson
SCHEDULE_DAYS = 14         # days shown on the coach's private schedule


def _int(v, default=None):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _remember(resp, phone, name):
    """Remember the guest on this browser (My bookings, form prefill) once they have shown they own a session."""
    try:
        from app.services import guest_history
        me = guest_history.current()
        if phone and (not me or me['phone'] != guest_history.phone_key(phone)):
            guest_history.remember(resp, phone, name)
    except Exception as exc:
        print('Remember guest error:', exc)
    return resp


def _me():
    try:
        from app.services import guest_history
        return guest_history.prefill() if guest_history.on() else {}
    except Exception:
        return {}


def _private(resp):
    """Pages reached by a secret link: never cached or indexed."""
    resp = make_response(resp)
    resp.headers['Cache-Control'] = 'no-store'
    resp.headers['X-Robots-Tag'] = 'noindex, nofollow'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


@public_bp.route('/coaches')
def coach_lessons():
    coaches = ls.bookable_coaches()
    chosen = None
    if request.args.get('coach_id'):
        chosen = next((c for c in coaches if c.id == _int(request.args.get('coach_id'))), None)
    if chosen is None and len(coaches) == 1:
        chosen = coaches[0]
    days = {c.id: [(d.isoformat(), d.weekday()) for d in ls.upcoming_days(c)] for c in coaches}
    cards = Coach.query.filter_by(is_active=True).order_by(Coach.id).all()
    return render_template('public/coaches.html', coaches=coaches, cards=cards, chosen=chosen, days=days, me=_me(),
                           max_hours=ls.MAX_HOURS, prefill_day=request.args.get('day') or '')


@public_bp.route('/coaches/<int:coach_id>')
def coach_profile(coach_id):
    """A coach's public page: photo, about, what they teach, their week and a booking button."""
    coach = db.session.get(Coach, coach_id)
    if not coach or not coach.is_active:
        abort(404)
    others = [c for c in Coach.query.filter_by(is_active=True).order_by(Coach.id).all() if c.id != coach.id][:6]
    week = [(d, coach.hours_for(d)) for d in range(7)] if coach.bookable else []
    given = coach.lessons.filter(CoachLesson.status == 'completed').count()
    s = ls.settings()
    wa = ls.wa_number(s.whatsapp or s.phone) if s else ''
    return render_template('public/coach_profile.html', coach=coach, others=others, week=week, given=given,
                           venue_wa=wa, sent=request.args.get('sent') == '1',
                           chosen=_int(request.args.get('package')), err=request.args.get('err'), me=_me())


@public_bp.route('/coaches/<int:coach_id>/package', methods=['POST'])
@rate_limit(limit=5, per_seconds=600, scope='coach_package')
def coach_package(coach_id):
    """A guest asks for a package of sessions; the team calls back to set the times."""
    from app.models.coach_training_request import CoachTrainingRequest
    coach = db.session.get(Coach, coach_id)
    if not coach or not coach.is_active:
        abort(404)
    f = request.form
    back = url_for('public.coach_profile', coach_id=coach.id) + '#packages'
    if (f.get('website') or '').strip():          # honeypot
        return redirect(back)
    pkg = coach.package(_int(f.get('package'), -1))
    name, phone = (f.get('name') or '').strip()[:120], (f.get('phone') or '').strip()[:20]
    if not pkg:
        return redirect(url_for('public.coach_profile', coach_id=coach.id, err='package') + '#packages')
    if not name or len(ls.phone_digits(phone)) < 7:
        return redirect(url_for('public.coach_profile', coach_id=coach.id, package=pkg['i'], err='details') + '#packages')
    level = f.get('level') if f.get('level') in CoachLesson.LEVELS else None
    req = CoachTrainingRequest(coach_id=coach.id, full_name=name, phone=phone, level=level,
                               note=(f.get('note') or '').strip()[:300] or None,
                               package_name=f"{pkg['sessions']} sessions", package_price=pkg['price'],
                               package_sessions=pkg['sessions'], status='new')
    db.session.add(req)
    db.session.commit()
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Package request', message=f"{name} · {coach.name} · {pkg['sessions']} sessions · {pkg['price']:,} IQD",
                      url='/admin/lessons#packages', ntype='lesson_request')
    except Exception as exc:
        print('Notify error:', exc)
    return _remember(redirect(url_for('public.coach_profile', coach_id=coach.id, sent=1) + '#packages'), phone, name)


@public_bp.route('/api/coaches/<int:coach_id>/slots')
@rate_limit(limit=90, per_seconds=60, scope='coach_slots')
def coach_slots(coach_id):
    coach = db.session.get(Coach, coach_id)
    day = _day(request.args.get('day'))
    if not coach or not coach.bookable or not day or day < date.today() \
            or day > date.today() + timedelta(days=ls.BOOK_AHEAD_DAYS):
        return jsonify({'success': False, 'slots': []})
    hours = max(1, min(ls.MAX_HOURS, _int(request.args.get('hours'), 1)))
    starts = ls.lesson_starts(coach, day, hours)
    return jsonify({'success': True, 'price': (coach.lesson_price or 0) * hours,
                    'slots': [{'hour': h, 'label': format_clock(st), 'end': format_clock(st + timedelta(hours=hours))}
                              for h, st, _court in starts]})


@public_bp.route('/coaches/book', methods=['POST'])
@rate_limit(limit=6, per_seconds=600, scope='coach_book')
def coach_book():
    f = request.form
    coach = db.session.get(Coach, _int(f.get('coach_id'), 0))
    if (f.get('website') or '').strip():          # honeypot: bots fill every field
        return redirect(url_for('public.coach_lessons'))
    try:
        lesson = ls.book(coach, _day(f.get('day')), f.get('hour'), _int(f.get('hours'), 1), f.get('name'),
                         f.get('phone'), players=_int(f.get('players'), 1), level=f.get('level'), note=f.get('note'))
    except ls.LessonError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('public.coach_lessons', coach_id=f.get('coach_id') or None, day=f.get('day') or None))
    return redirect(url_for('public.lesson_status', token=lesson.token, new=1))


def _lesson_or_404(token):
    lesson = CoachLesson.query.filter_by(token=token).first()
    if not lesson:
        abort(404)
    return lesson


def _guest_can_cancel(lesson):
    return lesson.is_active and lesson.start_at - datetime.now() >= timedelta(hours=GUEST_CANCEL_HOURS)


@public_bp.route('/lessons/<token>')
def lesson_status(token):
    lesson = _lesson_or_404(token)
    return _remember(_private(render_template('public/lesson_status.html', lesson=lesson, is_new=request.args.get('new') == '1',
                                    can_cancel=_guest_can_cancel(lesson), cancel_hours=GUEST_CANCEL_HOURS,
                                    venue_wa=ls.wa_number(ls.settings().whatsapp or ls.settings().phone))),
                     lesson.player_phone, lesson.player_name)


@public_bp.route('/lessons/<token>/cancel', methods=['POST'])
@rate_limit(limit=10, per_seconds=600, scope='lesson_cancel')
def lesson_cancel(token):
    lesson = _lesson_or_404(token)
    if not _guest_can_cancel(lesson):
        flash(f'Sessions can be cancelled online until {GUEST_CANCEL_HOURS} hours before they start. '
              f'Please message us on WhatsApp.', 'warning')
        return redirect(url_for('public.lesson_status', token=token))
    ls.cancel(lesson, 'Cancelled by the player')
    try:
        from app.services.notify import notify_admins
        notify_admins(title='Session cancelled by player',
                      message=f'{lesson.player_name} · {lesson.coach.name} · {lesson.day:%d %b} {format_clock(lesson.start_at)}',
                      url='/admin/lessons', ntype='lesson_request')
    except Exception as exc:
        print('Notify error:', exc)
    flash('Your session is cancelled.', 'success')
    return redirect(url_for('public.lesson_status', token=token))


@public_bp.route('/lessons/<token>/remind', methods=['POST'])
@rate_limit(limit=20, per_seconds=600, scope='guest_push')
def lesson_remind(token):
    """Reminders before a coach session, turned on from its private page."""
    from app.services import guest_push
    lesson = _lesson_or_404(token)
    if not guest_push.save(request.get_json(silent=True) or {}, lesson.player_name, coach_lesson_id=lesson.id):
        return jsonify({'success': False, 'message': 'Missing subscription'}), 400
    return jsonify({'success': True})


@public_bp.route('/coach/<token>')
def coach_schedule(token):
    coach = Coach.query.filter_by(schedule_token=token).first()
    if not coach or not token:
        abort(404)
    today = date.today()
    rows = coach.lessons.filter(CoachLesson.status.in_(('pending', 'confirmed', 'completed')),
                                CoachLesson.day >= today - timedelta(days=1),
                                CoachLesson.day < today + timedelta(days=SCHEDULE_DAYS)) \
        .order_by(CoachLesson.start_at).all()
    by_day = {}
    for x in rows:
        if x.day >= today:
            by_day.setdefault(x.day, []).append(x)
    order = venue_hours(ls.settings())
    month_start = today.replace(day=1)
    month_lessons = coach.lessons.filter(CoachLesson.status == 'completed', CoachLesson.day >= month_start).all()
    stats = {'month_lessons': len(month_lessons), 'month_hours': sum(x.hours for x in month_lessons),
             'upcoming': sum(1 for x in rows if x.is_active and x.start_at >= datetime.now())}
    packages = sorted((r for r in coach.training_requests if r.status == 'new'),
                      key=lambda r: r.created_at or datetime.min, reverse=True)
    return _private(render_template('public/coach_schedule.html', coach=coach, by_day=by_day, today=today,
                                    stats=stats, days=SCHEDULE_DAYS, packages=packages,
                                    weekly=[(d, [h for h in order if h in coach.hours_for(d)]) for d in range(7)]))
