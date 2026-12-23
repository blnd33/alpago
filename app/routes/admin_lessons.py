"""Admin: coach lessons and each coach's lesson settings.

Registers on the admin blueprint (endpoints admin.lesson*), gated by the Training
module and the "Manage bookings" permission like coaches.
"""
from datetime import date, datetime, timedelta

from flask import render_template, request, redirect, url_for, flash, abort, jsonify
from flask_login import login_required, current_user

from app import db
from app.models.coach import Coach
from app.models.coach_lesson import CoachLesson
from app.models.settings import Settings
from app.routes.admin import admin_bp
from app.services import lesson_service as ls
from app.services import noshow
from app.services.activity_service import log_activity
from app.utils.hours import venue_hours
from app.utils.permissions import permission_required
from app.utils.formatting import format_clock

PERM = 'can_manage_bookings'
WEEKDAYS = range(7)


def _int(v, default=None):
    try:
        return int(float(str(v).replace(',', '').strip()))
    except (TypeError, ValueError):
        return default


def _day(v):
    try:
        return datetime.strptime((v or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _log(action, lesson, title, amount=None, method='booking'):
    try:
        log_activity(action=action, entity_type='coach_lesson', entity_id=lesson.id, title=title,
                     note=f'{lesson.code} | {lesson.coach.name} | {lesson.player_name} | {lesson.day:%Y-%m-%d} {format_clock(lesson.start_at)}',
                     amount=int(amount) if amount else None, payment_method=method)
    except Exception as exc:
        print('Activity log error:', exc)


def _lesson_or_404(lesson_id):
    return db.session.get(CoachLesson, lesson_id) or abort(404)


def _back():
    nxt = request.form.get('next') or ''
    return redirect(nxt if nxt.startswith('/admin/') else url_for('admin.lessons'))


# ===========================================================================
# Lessons
# ===========================================================================
@admin_bp.route('/lessons')
@login_required
@permission_required(PERM)
def lessons():
    view = request.args.get('view', 'upcoming')
    coach_id = _int(request.args.get('coach_id'))
    now = datetime.now()
    q = CoachLesson.query
    if coach_id:
        q = q.filter(CoachLesson.coach_id == coach_id)
    if view == 'pending':
        q = q.filter(CoachLesson.status == 'pending').order_by(CoachLesson.start_at)
    elif view == 'today':
        today = date.today()
        q = q.filter(CoachLesson.day == today).order_by(CoachLesson.start_at)
    elif view == 'past':
        q = q.filter(CoachLesson.start_at < now).order_by(CoachLesson.start_at.desc())
    elif view == 'unpaid':
        q = q.filter(CoachLesson.start_at < now, CoachLesson.status.in_(('confirmed', 'completed')),
                     CoachLesson.paid_amount == 0).order_by(CoachLesson.start_at.desc())
    else:
        view = 'upcoming'
        q = q.filter(CoachLesson.start_at >= now - timedelta(hours=ls.MAX_HOURS),
                     CoachLesson.status.in_(CoachLesson.ACTIVE)).order_by(CoachLesson.start_at)
    rows = q.limit(300).all()

    month_start = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)   # paid_at is local time
    week_end = now + timedelta(days=7)
    stats = {
        'pending': CoachLesson.query.filter_by(status='pending').count(),
        'week': CoachLesson.query.filter(CoachLesson.status.in_(CoachLesson.ACTIVE), CoachLesson.start_at >= now,
                                         CoachLesson.start_at < week_end).count(),
        'month_paid': sum(x.paid_amount or 0 for x in CoachLesson.query.filter(CoachLesson.paid_at >= month_start).all()),
        'unpaid': CoachLesson.query.filter(CoachLesson.start_at < now, CoachLesson.status.in_(('confirmed', 'completed')),
                                           CoachLesson.paid_amount == 0).count(),
    }
    coaches = Coach.query.filter_by(is_active=True).order_by(Coach.id).all()
    s = Settings.query.first()
    from app.models.coach_training_request import CoachTrainingRequest as PR
    packages = PR.query.filter_by(status='new').order_by(PR.created_at.desc()).limit(100).all()
    return render_template('admin/lessons.html', packages=packages,
                           pkg_wa={r.id: ls.wa_number(r.phone) for r in packages}, lessons=rows, view=view, coach_id=coach_id, coaches=coaches,
                           stats=stats, courts=ls.courts(), hours=venue_hours(s), today=date.today(),
                           remind_due={x.id for x in rows if ls.is_reminder_due(x)},
                           noshows=noshow.counts(x.player_phone for x in rows),
                           wa={x.id: ls.player_whatsapp(x, url_for('public.lesson_status', token=x.token, _external=True))
                               for x in rows})


@admin_bp.route('/lessons/packages/<int:req_id>', methods=['POST'])
@login_required
@permission_required(PERM)
def lesson_package_done(req_id):
    """Mark a package request as handled (the team called the player back), or delete it."""
    from app.models.coach_training_request import CoachTrainingRequest as PR
    req = db.session.get(PR, req_id) or abort(404)
    if request.form.get('action') == 'delete':
        db.session.delete(req)
    else:
        req.status = 'done'
        try:
            log_activity(action='package_request_done', entity_type='coach', entity_id=req.coach_id,
                         title='Package request handled', note=f'{req.full_name} · {req.package_name} · {req.package_price or 0:,} IQD',
                         payment_method='system')
        except Exception as exc:
            print('Activity log error:', exc)
    db.session.commit()
    return redirect(url_for('admin.lessons') + '#packages')


@admin_bp.route('/lessons/api/slots')
@login_required
@permission_required(PERM)
def lesson_slots():
    """Free start times for the add-lesson form."""
    coach = db.session.get(Coach, _int(request.args.get('coach_id'), 0))
    day = _day(request.args.get('day'))
    if not coach or not day:
        return jsonify({'success': False, 'slots': []})
    starts = ls.lesson_starts(coach, day, _int(request.args.get('hours'), 1))
    return jsonify({'success': True, 'teaching': coach.hours_for(day.weekday()),
                    'slots': [{'hour': h, 'label': f'{format_clock(st)}', 'court': c.name} for h, st, c in starts]})


@admin_bp.route('/lessons', methods=['POST'])
@login_required
@permission_required(PERM)
def lesson_create():
    f = request.form
    coach = db.session.get(Coach, _int(f.get('coach_id'), 0))
    try:
        lesson = ls.book(coach, _day(f.get('day')), f.get('hour'), _int(f.get('hours'), 1), f.get('name'), f.get('phone'),
                         players=_int(f.get('players'), 1), level=f.get('level'), note=f.get('note'), source='admin',
                         user_id=current_user.id, stadium_id=_int(f.get('stadium_id')) or None,
                         check_hours=f.get('any_time') != '1')
    except ls.LessonError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return redirect(url_for('admin.lessons'))
    price = _int(f.get('price'))
    if price is not None and price >= 0 and price != lesson.price:
        lesson.price = price
        db.session.commit()
    _log('add_lesson', lesson, 'Booked a session', lesson.price)
    flash(f'Session {lesson.code} booked: {lesson.player_name} with {lesson.coach.name}, '
          f'{lesson.day:%a %d %b} {lesson.time_label} on {lesson.court_name}.', 'success')
    return redirect(url_for('admin.lessons', view='upcoming'))


@admin_bp.route('/lessons/<int:lesson_id>/status', methods=['POST'])
@login_required
@permission_required(PERM)
def lesson_status(lesson_id):
    lesson = _lesson_or_404(lesson_id)
    action = request.form.get('action')
    try:
        if action == 'confirm':
            ls.confirm(lesson)
            msg = f'Session {lesson.code} confirmed. Send the player a WhatsApp confirmation.'
        elif action == 'cancel':
            ls.cancel(lesson, request.form.get('reason'))
            msg = f'Session {lesson.code} cancelled and its court freed.'
        elif action in ('completed', 'no_show'):
            ls.set_outcome(lesson, action)
            msg = f'Session {lesson.code} marked {"done" if action == "completed" else "no-show"}.'
        else:
            raise ls.LessonError('Unknown action.')
    except ls.LessonError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return _back()
    _log(f'lesson_{action}', lesson, f'Session {action.replace("_", "-")}')
    flash(msg, 'success')
    return _back()


@admin_bp.route('/lessons/<int:lesson_id>/paid', methods=['POST'])
@login_required
@permission_required(PERM)
def lesson_paid(lesson_id):
    lesson = _lesson_or_404(lesson_id)
    amount = _int(request.form.get('amount'), lesson.price)
    method = request.form.get('method') if request.form.get('method') in ('cash', 'card') else 'cash'
    try:
        ls.mark_paid(lesson, amount, method)
    except ls.LessonError as exc:
        db.session.rollback()
        flash(str(exc), 'warning')
        return _back()
    _log('lesson_paid', lesson, 'Session paid', amount, method)
    flash(f'Session {lesson.code}: {amount:,} IQD received ({method}).' if amount else f'Session {lesson.code} marked unpaid.',
          'success')
    return _back()


# ===========================================================================
# A coach's lesson settings: price, weekly hours, private schedule link
# ===========================================================================
@admin_bp.route('/coaches/<int:coach_id>/lessons', methods=['GET', 'POST'])
@login_required
@permission_required(PERM)
def lesson_coach_settings(coach_id):
    coach = db.session.get(Coach, coach_id) or abort(404)
    s = Settings.query.first()
    hours = venue_hours(s)
    if request.method == 'POST':
        f = request.form
        coach.takes_lessons = f.get('takes_lessons') == '1'
        coach.lesson_price = max(0, _int(f.get('lesson_price'), 0) or 0)
        coach.phone = (f.get('phone') or '').strip()[:20] or None
        mode = f.get('pay_mode') if f.get('pay_mode') in ('percent', 'hourly') else None
        rate = max(0, _int(f.get('pay_rate'), 0) or 0)
        if mode == 'percent':
            rate = min(rate, 100)
        coach.pay_mode, coach.pay_rate = (mode, rate) if mode and rate else (None, None)
        coach.set_weekly_hours({d: [h for h in hours if f.get(f'h_{d}_{h}')] for d in WEEKDAYS})
        coach.ensure_token()
        db.session.commit()
        try:
            log_activity(action='update_coach_lessons', entity_type='coach', entity_id=coach.id,
                         title='Updated session settings', note=coach.name, payment_method='system')
        except Exception as exc:
            print('Activity log error:', exc)
        if coach.takes_lessons and not coach.has_hours:
            flash('Saved. Tick the hours the coach teaches so guests can book.', 'warning')
        else:
            flash(f'Session settings for {coach.name} saved.', 'success')
        return redirect(url_for('admin.lesson_coach_settings', coach_id=coach.id))
    if not coach.schedule_token:
        coach.ensure_token()
        db.session.commit()
    link = url_for('public.coach_schedule', token=coach.schedule_token, _external=True)
    upcoming = coach.lessons.filter(CoachLesson.status.in_(CoachLesson.ACTIVE),
                                    CoachLesson.start_at >= datetime.now()).order_by(CoachLesson.start_at).limit(10).all()
    return render_template('admin/lesson_coach_settings.html', coach=coach, hours=hours, weekdays=WEEKDAYS,
                           link=link, wa=ls.coach_whatsapp(coach, link), upcoming=upcoming,
                           public_url=url_for('public.coach_lessons', coach_id=coach.id, _external=True))


@admin_bp.route('/lessons/earnings')
@login_required
@permission_required('can_view_reports')
def lesson_earnings():
    """What each coach earned this month and what the club still owes them."""
    from app.services import coach_pay
    start, rows, totals = coach_pay.summary(request.args.get('month'))
    prev = date(start.year - (start.month == 1), (start.month - 2) % 12 + 1, 1)
    nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    this_month = date.today().replace(day=1)
    return render_template('admin/lesson_earnings.html', start=start, rows=rows, totals=totals,
                           prev=f'{prev:%Y-%m}', next=f'{nxt:%Y-%m}' if nxt <= this_month else None)


@admin_bp.route('/lessons/earnings/payout', methods=['POST'])
@login_required
@permission_required('can_view_reports')
def lesson_payout():
    from app.services import coach_pay
    coach = db.session.get(Coach, _int(request.form.get('coach_id'), 0)) or abort(404)
    start, _end = coach_pay.month_bounds(request.form.get('month'))
    amount = _int(''.join(ch for ch in (request.form.get('amount') or '') if ch.isdigit()), 0) or 0
    if amount <= 0:
        flash('Enter the amount paid.', 'warning')
    else:
        e = coach_pay.record_payout(coach, start, amount, request.form.get('method'), current_user.id,
                                    (request.form.get('note') or '').strip()[:120] or None)
        try:
            log_activity(action='coach_payout', entity_type='coach', entity_id=coach.id, title='Paid coach',
                         note=f'{coach.name} · {start:%B %Y}', amount=amount, payment_method='expense')
        except Exception as exc:
            print('Activity log error:', exc)
        flash(f'{amount:,} IQD paid to {coach.name} for {start:%B %Y}, saved under expenses.', 'success')
    return redirect(url_for('admin.lesson_earnings', month=f'{start:%Y-%m}'))


@admin_bp.route('/coaches/<int:coach_id>/lessons/link', methods=['POST'])
@login_required
@permission_required(PERM)
def lesson_coach_new_link(coach_id):
    coach = db.session.get(Coach, coach_id) or abort(404)
    coach.rotate_token()
    db.session.commit()
    flash('New schedule link made. The old link no longer works: send the coach the new one.', 'success')
    return redirect(url_for('admin.lesson_coach_settings', coach_id=coach.id))
