# app/routes/admin.py
from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash, send_file
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename
from functools import wraps
from app import db

from app.models.stadium import Stadium
from app.models.booking import Booking
from app.models.settings import Settings
from app.models.product import Product
from app.models.category import Category
from app.models.order import Order, OrderItem
from app.models.user import User
from app.models.expense import Expense
from datetime import datetime, date, timedelta, time
import os
import random
import io
import json
from app.models.coach import Coach
from app.models.coach_training_request import CoachTrainingRequest
from app.models.gaming_station import GamingStation
from app.models.gaming_booking import GamingBooking
from app.models.push_subscription import PushSubscription
from app.services.push_service import get_vapid_public_key

# Notifications
from app.services.notify import notify_admins
from sqlalchemy import func
from app.models.notification import Notification
from app.models.manual_debt import ManualDebt
from app.services.tapane_service import (
    sync_booking_to_tapane,
    sync_booking_status_to_tapane,
    sync_tapane_bookings_to_local,
)

# Services
from app.services.google_sheets import send_booking_to_sheet
from app.services.barcode_service import BarcodeService, XPrinterService

# ✅ Activity log
from app.models.activity_log import ActivityLog
from app.services.activity_service import log_activity
from app.utils.formatting import format_clock

# POS
try:
    from app.models.pos_session import POSSession
except Exception:
    POSSession = None

# ✅ Image compression (Pillow)
try:
    from app.utils.image_tools import compress_product_image
except Exception:
    compress_product_image = None


def to_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower()
    return v in ("1", "true", "yes", "y", "on")


def generate_product_barcode():
    prefix = "743"
    timestamp = datetime.now().strftime("%y%m%d")
    random_part = ''.join([str(random.randint(0, 9)) for _ in range(3)])
    barcode_12 = f"{prefix}{timestamp}{random_part}"
    total = 0
    for i, digit in enumerate(barcode_12):
        if i % 2 == 0:
            total += int(digit)
        else:
            total += int(digit) * 3
    check_digit = (10 - (total % 10)) % 10
    return f"{barcode_12}{check_digit}"


admin_bp = Blueprint('admin', __name__)

from app.utils.permissions import super_admin_required, permission_required, first_allowed_endpoint  # noqa: E402
from app.utils.hours import venue_hours, venue_day_filter  # noqa: E402
from app.services.push_service import send_push_to_booking_customer, booking_whatsapp_url  # noqa: E402
from app.services.google_sheets import sheets_enabled  # noqa: E402
from app.translations_legacy import server_text as _tr
from app.services.waitlist_service import on_booking_freed  # noqa: E402


def _refund_card(booking):
    """Booking paid with card credit: give the credit (and free hour / stamp) back."""
    if not getattr(booking, 'member_id', None):
        return 0
    try:
        from app.services.membership_service import refund_booking
        return refund_booking(booking)
    except Exception as exc:
        db.session.rollback()
        print('Card refund error:', exc)
        return 0


UPLOAD_FOLDER = 'app/static/images/products'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}
COACH_UPLOAD_FOLDER = 'app/static/images/coaches'


def save_coach_image(file):
    os.makedirs(COACH_UPLOAD_FOLDER, exist_ok=True)
    filename = secure_filename(file.filename)
    base = os.path.splitext(filename)[0]
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    temp_name = f"temp_{stamp}_{filename}"
    temp_path = os.path.join(COACH_UPLOAD_FOLDER, temp_name)
    file.save(temp_path)
    final_name = f"{stamp}_{base}.webp"
    final_path = os.path.join(COACH_UPLOAD_FOLDER, final_name)
    if compress_product_image:
        try:
            out_path = compress_product_image(input_path=temp_path, output_path=final_path, max_size=(1200, 1200), quality=82, to_webp=True)
            try:
                os.remove(temp_path)
            except Exception:
                pass
            return f"images/coaches/{os.path.basename(out_path)}"
        except Exception:
            pass
    fallback_name = f"{stamp}_{filename}"
    fallback_path = os.path.join(COACH_UPLOAD_FOLDER, fallback_name)
    try:
        os.replace(temp_path, fallback_path)
    except Exception:
        fallback_name = temp_name
    return f"images/coaches/{fallback_name}"


def delete_coach_image(image_path):
    if not image_path:
        return
    image_path = str(image_path).strip()
    protected = {'images/coming-soon.jpg', 'images/coach.jpg', 'images/blackcourt.jpg'}
    if image_path in protected:
        return
    full_path = os.path.join('app/static', image_path.replace('images/', 'images/', 1))
    if os.path.exists(full_path):
        try:
            os.remove(full_path)
        except Exception:
            pass






@admin_bp.route('/receipt-archive')
@login_required
@permission_required('can_view_reports')
def receipt_archive():
    from app.models.pos_session import POSSession

    period         = request.args.get('period', 'today')
    session_type   = request.args.get('session_type', 'all')
    payment        = request.args.get('payment', 'all')
    search         = (request.args.get('search') or '').strip()
    date_from      = request.args.get('date_from', '')
    date_to        = request.args.get('date_to', '')

    today = datetime.now().date()

    if period == 'today':
        start_date = datetime.combine(today, datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'yesterday':
        y = today - timedelta(days=1)
        start_date = datetime.combine(y, datetime.min.time())
        end_date   = datetime.combine(y, datetime.max.time())
    elif period == 'week':
        start_date = datetime.combine(today - timedelta(days=7), datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'month':
        start_date = datetime.combine(today.replace(day=1), datetime.min.time())
        end_date   = datetime.combine(today, datetime.max.time())
    elif period == 'custom' and date_from and date_to:
        try:
            start_date = datetime.combine(datetime.strptime(date_from, '%Y-%m-%d').date(), datetime.min.time())
            end_date   = datetime.combine(datetime.strptime(date_to, '%Y-%m-%d').date(), datetime.max.time())
        except ValueError:
            start_date = end_date = None
    else:
        start_date = end_date = None

    query = POSSession.query.filter(POSSession.status == 'paid')
    if start_date: query = query.filter(POSSession.created_at >= start_date)
    if end_date:   query = query.filter(POSSession.created_at <= end_date)
    if session_type != 'all': query = query.filter(POSSession.session_type == session_type)
    if payment != 'all':      query = query.filter(POSSession.payment_method == payment)
    if search:
        query = query.filter(db.or_(
            POSSession.customer_name.ilike(f'%{search}%'),
            POSSession.customer_phone.ilike(f'%{search}%'),
        ))

    sessions       = query.order_by(POSSession.created_at.desc()).all()
    # ✅ الصافي بعد الإرجاع/الاستبدال — لا نستخدم total_amount مباشرة
    total_revenue  = sum(s.get_net_total() for s in sessions)
    total_discount = sum((s.auto_discount or 0) + (s.manual_discount or 0) for s in sessions)
    total_refunded = sum(s.get_refunded_total() for s in sessions)
    count          = len(sessions)

    return render_template('admin/receipt_archive.html',
        sessions=sessions, total_revenue=total_revenue,
        total_discount=total_discount, total_refunded=total_refunded,
        count=count,
        period=period, session_type=session_type,
        payment=payment, search=search,
        date_from=date_from, date_to=date_to,
    )


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def save_product_image(file):
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    filename = secure_filename(file.filename)
    base = os.path.splitext(filename)[0]
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    temp_name = f"temp_{stamp}_{filename}"
    temp_path = os.path.join(UPLOAD_FOLDER, temp_name)
    file.save(temp_path)
    final_name = f"{stamp}_{base}.webp"
    final_path = os.path.join(UPLOAD_FOLDER, final_name)
    if compress_product_image:
        try:
            out_path = compress_product_image(input_path=temp_path, output_path=final_path, max_size=(900, 900), quality=78, to_webp=True)
            try:
                os.remove(temp_path)
            except Exception:
                pass
            return os.path.basename(out_path)
        except Exception:
            pass
    fallback_name = f"{stamp}_{filename}"
    fallback_path = os.path.join(UPLOAD_FOLDER, fallback_name)
    try:
        os.replace(temp_path, fallback_path)
    except Exception:
        fallback_name = temp_name
    return fallback_name


def _pending_lessons():
    try:
        from app.models.coach_lesson import CoachLesson
        return CoachLesson.query.filter_by(status='pending').count()
    except Exception:
        db.session.rollback()
        return 0


# =====================================================================
# ✅ FIX 1: inject_admin_counts — فصل pending عن pending_cancel
# =====================================================================
@admin_bp.app_context_processor
def inject_admin_counts():
    if not current_user.is_authenticated:
        return {
            'low_stock_count': 0,
            'waitlist_count': 0,
            'pending_bookings_count': 0,
            'pending_orders_count': 0,
            'new_training_requests_count': 0,
            'pending_lessons_count': 0,
            'cancel_requests_count': 0
        }

    # ✅ pending فقط — لا يشمل pending_cancel
    pending_bookings_count = Booking.query.filter(
        Booking.status == 'pending'
    ).count()

    pending_orders_count = Order.query.filter_by(status='pending').count()
    new_training_requests_count = CoachTrainingRequest.query.filter_by(status='new').count()

    # ✅ cancel requests عداد منفصل
    cancel_requests_count = Booking.query.filter_by(status='pending_cancel').count()

    low_stock_count = waitlist_count = pending_lessons_count = 0
    try:
        if current_user.has_perm('can_manage_products'):
            from app.services.stock_alerts import low_stock_products
            low_stock_count = len(low_stock_products())
        if current_user.has_perm('can_manage_bookings'):
            from app.services.waitlist_service import waiting_count
            waitlist_count = waiting_count()
            from app.models.coach_lesson import CoachLesson
            pending_lessons_count = CoachLesson.query.filter_by(status='pending').count()
    except Exception:
        db.session.rollback()

    return {
        'pending_lessons_count': pending_lessons_count,
        'low_stock_count': low_stock_count,
        'waitlist_count': waitlist_count,
        'pending_bookings_count': pending_bookings_count,
        'pending_orders_count': pending_orders_count,
        'new_training_requests_count': new_training_requests_count,
        'cancel_requests_count': cancel_requests_count
    }


@admin_bp.route('/tapane/sync-bookings', methods=['POST', 'GET'])
@login_required
@permission_required('can_manage_bookings')
def sync_tapane_bookings():
    try:
        date_filter = (request.values.get('date') or '').strip()
        field_ids = request.values.getlist('field_id')
        if not field_ids:
            single_field = (request.values.get('field_id') or '').strip()
            if single_field:
                field_ids = [single_field]

        ok, result = sync_tapane_bookings_to_local(date=date_filter or None, field_ids=field_ids or None, page_size=100)

        if not ok:
            message = result.get('error') or 'Tapane sync failed'
            if request.is_json:
                return jsonify({'success': False, 'message': message, 'result': result}), 500
            flash(_tr('فشل مزامنة Tapane: {p0}', p0=message), 'danger')
            return redirect(url_for('admin.manage_bookings', source='tapane'))

        created_count = int(result.get('created', 0))
        updated_count = int(result.get('updated', 0))
        seen_count = int(result.get('seen', 0))
        errors = result.get('errors', [])
        msg = _tr('تمت مزامنة Tapane بنجاح ✅ | Seen: {p0} | Created: {p1} | Updated: {p2}', p0=seen_count, p1=created_count, p2=updated_count)
        if errors:
            msg += f' | Errors: {len(errors)}'

        try:
            log_activity(action="sync_tapane_bookings", entity_type="booking", entity_id=None,
                title="Synced Tapane bookings", note=msg, payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)

        if request.is_json:
            return jsonify({'success': True, 'message': msg, 'result': result}), 200

        flash(msg, 'success')
        return redirect(url_for('admin.manage_bookings', source='tapane'))

    except Exception as e:
        if request.is_json:
            return jsonify({'success': False, 'message': str(e)}), 500
        flash(_tr('خطأ أثناء مزامنة Tapane: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_bookings', source='tapane'))


@admin_bp.route('/')
@login_required
def admin_home():
    endpoint = first_allowed_endpoint(current_user)
    if endpoint:
        return redirect(url_for(endpoint))
    flash('Your account has no permissions yet. Ask the super admin to grant access.', 'danger')
    return redirect(url_for('auth.logout'))


@admin_bp.route('/dashboard')
@login_required
@permission_required('can_access_dashboard')
def dashboard():
    total_bookings = Booking.query.count()
    total_revenue = db.session.query(db.func.sum(Booking.final_price)).filter(Booking.status.in_(['confirmed', 'completed'])).scalar() or 0
    today_bookings = Booking.query.filter(Booking.date == date.today()).count()
    today_revenue = db.session.query(db.func.sum(Booking.final_price)).filter(
        Booking.status.in_(['confirmed', 'completed']), Booking.date == date.today()).scalar() or 0
    pending_bookings = Booking.query.filter(Booking.status.in_(['pending', 'pending_cancel'])).count()
    total_products = Product.query.filter_by(is_active=True).count()
    total_orders = Order.query.count()
    pending_orders = Order.query.filter_by(status='pending').count()
    store_revenue = db.session.query(db.func.sum(Order.total_price)).filter(Order.status.in_(['confirmed', 'completed', 'delivered'])).scalar() or 0
    stadiums = Stadium.query.all()
    recent_bookings = Booking.query.order_by(Booking.created_at.desc()).limit(5).all()
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(5).all()
    pending_booking_list = Booking.query.filter_by(status='pending').order_by(Booking.created_at.desc()).limit(5).all()
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    today_logs = ActivityLog.query.filter(ActivityLog.created_at >= start, ActivityLog.created_at < end).order_by(ActivityLog.created_at.desc()).limit(30).all()

    timeline = _build_day_timeline(date.today())

    low_stock = []
    if current_user.has_perm('can_manage_products'):
        from app.services.stock_alerts import low_stock_products
        low_stock = low_stock_products()

    return render_template('admin/dashboard.html', timeline=timeline, low_stock=low_stock,
        total_bookings=total_bookings, total_revenue=total_revenue,
        today_revenue=today_revenue, today_bookings=today_bookings,
        pending_bookings=pending_bookings, total_products=total_products,
        total_orders=total_orders, pending_orders=pending_orders,
        store_revenue=store_revenue, stadiums=stadiums,
        recent_bookings=recent_bookings, recent_orders=recent_orders,
        pending_booking_list=pending_booking_list, today_logs=today_logs)


def _build_day_timeline(day):
    """Read-only grid of one venue day: hours x courts, filled from bookings."""
    settings = Settings.query.first()
    hours = venue_hours(settings)
    courts = Stadium.query.filter_by(is_active=True).order_by(Stadium.sort_order, Stadium.id).all()
    rows = Booking.query.filter(
        venue_day_filter(Booking, day, settings),
        Booking.status.in_(['pending', 'confirmed', 'completed', 'pending_cancel'])
    ).all()
    blocks = {c.id: [] for c in courts}
    index = {h: i for i, h in enumerate(hours)}
    for b in rows:
        if b.stadium_id not in blocks or not b.start_time:
            continue
        start = index.get(b.start_time.hour)
        if start is None:
            continue
        span = max(1, min(int(b.duration_hours or 1), len(hours) - start))
        blocks[b.stadium_id].append({
            'id': b.id, 'code': b.code, 'name': b.customer_name, 'status': b.status,
            'start': start, 'span': span, 'url': url_for('admin.booking_detail', booking_id=b.id),
            'label': f"{format_clock(b.start_time)}–{format_clock(b.end_time) if b.end_time else ''}",
        })
    # Court closures, drawn as grey blocks over the hours they cover.
    from app.services.slots import slot_start, blocked_hours
    if hours:
        day_start = slot_start(day, hours[0], settings)
        day_end = slot_start(day, hours[-1], settings) + timedelta(hours=1)
        for c in courts:
            closed = blocked_hours(c.id, day_start, day_end)
            run = None
            for i, h in enumerate(hours):
                blk = closed.get(slot_start(day, h, settings))
                if blk and run and run['block'] is blk:
                    run['span'] += 1
                    continue
                if run:
                    blocks[c.id].append(_closure_item(run))
                run = {'block': blk, 'start': i, 'span': 1} if blk else None
            if run:
                blocks[c.id].append(_closure_item(run))
    now_hour = datetime.now().hour
    return {
        'day': day, 'hours': hours, 'courts': courts, 'blocks': blocks,
        'now_index': index.get(now_hour) if day == date.today() else None,
        'count': len(rows),
    }


def _closure_item(run):
    blk = run['block']
    return {'id': None, 'code': None, 'name': blk.reason or 'Closed', 'status': 'closed',
            'start': run['start'], 'span': run['span'], 'url': url_for('admin.court_closures'),
            'label': f"{format_clock(blk.start_at, '%d %b')} – {format_clock(blk.end_at, '%d %b')}"}


@admin_bp.route('/api/timeline')
@login_required
@permission_required('can_access_dashboard')
def timeline_api():
    try:
        day = datetime.strptime(request.args.get('date', ''), '%Y-%m-%d').date()
    except ValueError:
        day = date.today()
    tl = _build_day_timeline(day)
    return jsonify({'success': True, 'date': str(day), 'hours': tl['hours'], 'now_index': tl['now_index'],
                    'courts': [{'id': c.id, 'name': c.name, 'blocks': tl['blocks'][c.id]} for c in tl['courts']]})


# ========================================
# COACH TRAINING REQUESTS
# ========================================

@admin_bp.route('/training-requests')
@login_required
@permission_required('can_manage_bookings')
def manage_training_requests():
    from sqlalchemy import or_
    status_filter = request.args.get('status', 'all').strip()
    coach_filter = request.args.get('coach_id', 'all').strip()
    search_q = request.args.get('q', '').strip()
    query = CoachTrainingRequest.query
    if status_filter != 'all':
        query = query.filter(CoachTrainingRequest.status == status_filter)
    if coach_filter != 'all':
        try:
            query = query.filter(CoachTrainingRequest.coach_id == int(coach_filter))
        except (ValueError, TypeError):
            pass
    if search_q:
        like = f"%{search_q}%"
        query = query.filter(or_(CoachTrainingRequest.full_name.ilike(like), CoachTrainingRequest.phone.ilike(like)))
    requests_list = query.order_by(CoachTrainingRequest.created_at.desc()).all()
    coaches = Coach.query.order_by(Coach.id.asc()).all()
    return render_template('admin/training_requests.html', requests_list=requests_list, coaches=coaches,
        current_status=status_filter, current_coach=coach_filter, current_q=search_q)


@admin_bp.route('/api/training-request/<int:request_id>/status', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def update_training_request_status(request_id):
    training_request = CoachTrainingRequest.query.get(request_id)
    if not training_request:
        return jsonify({'success': False, 'message': _tr('طلب التدريب غير موجود')}), 404
    data = request.json or {}
    new_status = (data.get('status') or '').strip().lower()
    allowed_statuses = ['new', 'contacted', 'scheduled', 'cancelled']
    if new_status not in allowed_statuses:
        return jsonify({'success': False, 'message': _tr('حالة غير صالحة')}), 400
    old_status = training_request.status
    training_request.status = new_status
    db.session.commit()
    try:
        log_activity(action="update_training_request_status", entity_type="coach_training_request",
            entity_id=training_request.id, title="Updated training request status",
            note=f"{training_request.full_name} | Old: {old_status} -> New: {new_status}", payment_method="system")
    except Exception as e:
        print("❌ Activity log error:", e)
    return jsonify({'success': True, 'message': _tr('تم تحديث حالة طلب التدريب بنجاح'),
        'request_id': training_request.id, 'old_status': old_status, 'new_status': new_status})


@admin_bp.route('/api/training-request/<int:request_id>', methods=['DELETE'])
@login_required
@permission_required('can_manage_bookings')
def delete_training_request(request_id):
    training_request = CoachTrainingRequest.query.get(request_id)
    if not training_request:
        return jsonify({'success': False, 'message': _tr('طلب التدريب غير موجود')}), 404
    try:
        rid = training_request.id
        name = training_request.full_name
        db.session.delete(training_request)
        db.session.commit()
        try:
            log_activity(action="delete_training_request", entity_type="coach_training_request",
                entity_id=rid, title="Deleted training request", note=f"{name}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم حذف طلب التدريب بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ========================================
# PENDING BOOKINGS & CANCEL REQUESTS
# ========================================

def _map_local_status_to_external_event(status: str):
    status = (status or '').strip().lower()
    mapping = {
        'pending': 'booking.created',
        'confirmed': 'booking.accepted',
        'completed': 'booking.completed',
        'cancelled': 'booking.cancelled'
    }
    return mapping.get(status)


def _sync_booking_after_admin_status_change(booking, target_status):
    tapane_synced = False
    tapane_error = None
    from flask import current_app
    if not current_app.module_on('tapane'):
        return False, None
    try:
        if booking.source == 'website':
            if target_status == 'confirmed':
                if booking.external_booking_id:
                    ok, result = sync_booking_status_to_tapane(booking, target_status)
                else:
                    ok, result = sync_booking_to_tapane(booking)
            else:
                if booking.external_booking_id:
                    ok, result = sync_booking_status_to_tapane(booking, target_status)
                else:
                    return False, None
        elif booking.source == 'tapane':
            if target_status in ('confirmed', 'cancelled', 'completed'):
                if booking.external_booking_id:
                    ok, result = sync_booking_status_to_tapane(booking, target_status)
                else:
                    return False, "Missing external_booking_id"
            else:
                return False, None

        tapane_synced = bool(ok)
        if not ok:
            tapane_error = str(result)
            print("❌ Tapane sync failed:", result)
            return tapane_synced, tapane_error  # ← don't crash, just return

        if hasattr(booking, 'last_synced_at'):
            booking.last_synced_at = datetime.utcnow()
        mapped_external = _map_local_status_to_external_event(target_status)
        if mapped_external and hasattr(booking, 'external_status'):
            booking.external_status = mapped_external
        db.session.commit()
        return tapane_synced, None

    except Exception as e:
        tapane_error = str(e)
        print("❌ Tapane sync error:", e)
        return False, tapane_error  # ← never raise, always return


def _notify_customer(booking, status):
    """Push to the customer if they subscribed; always return a WhatsApp fallback link."""
    settings = Settings.query.first()
    site = (settings.site_name if settings else None) or 'Alpago'
    titles = {'confirmed': f'{site}: booking confirmed', 'cancelled': f'{site}: booking not confirmed'}
    when = format_clock(booking.start_time) if booking.start_time else ''
    body = f"{booking.code} · {booking.stadium.name if booking.stadium else ''} · {booking.display_date_str} {when}"
    pushed = send_push_to_booking_customer(booking, titles.get(status, site), body, url='/')
    return {'customer_pushed': pushed > 0, 'whatsapp_url': booking_whatsapp_url(booking, status, site)}


# =====================================================================
# ✅ FIX 2: pending_bookings — pending فقط، cancel requests منفصلة
# =====================================================================
@admin_bp.route('/pending-bookings')
@login_required
@permission_required('can_manage_bookings')
def pending_bookings():
    # ✅ pending فقط — لا يشمل pending_cancel
    bookings = Booking.query.filter(
        Booking.status == 'pending'
    ).order_by(Booking.created_at.desc()).all()
    stadiums = Stadium.query.all()
    return render_template('admin/pending_bookings.html', bookings=bookings, stadiums=stadiums)


# ✅ صفحة Cancel Requests المنفصلة
@admin_bp.route('/cancel-requests')
@login_required
@permission_required('can_manage_bookings')
def cancel_requests():
    # ✅ pending_cancel فقط
    bookings = Booking.query.filter(
        Booking.status == 'pending_cancel'
    ).order_by(Booking.created_at.desc()).all()
    return render_template('admin/cancel_requests.html', bookings=bookings)


@admin_bp.route('/api/booking/<int:booking_id>/approve', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def approve_booking(booking_id):
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404
    if booking.status != 'pending':
        return jsonify({'success': False, 'message': 'This booking is no longer pending.'}), 400

    booking.status = 'confirmed'
    booking.confirmed_at = datetime.utcnow()
    if hasattr(booking, 'confirmed_by'):
        booking.confirmed_by = current_user.id

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Database error: {str(e)}'}), 500

    tapane_synced, tapane_error = _sync_booking_after_admin_status_change(booking, 'confirmed')

    try:
        notify_admins(title="Booking approved ✅", message=f"Booking #{booking.id} confirmed for {booking.customer_name}",
            url=f"/admin/booking/{booking.id}", ntype="booking_approved")
    except Exception as e:
        print("❌ Notification error:", e)

    customer = _notify_customer(booking, 'confirmed')

    if not getattr(booking, 'sheet_sent', False) and sheets_enabled():
        try:
            send_booking_to_sheet(booking)
            if hasattr(booking, 'sheet_sent'):
                booking.sheet_sent = True
            if hasattr(booking, 'sheet_sent_at'):
                booking.sheet_sent_at = datetime.utcnow()
            if hasattr(booking, 'sheet_last_error'):
                booking.sheet_last_error = None
            db.session.commit()
        except Exception as e:
            err = str(e)
            print("❌ Google Sheets error:", err)
            if hasattr(booking, 'sheet_last_error'):
                booking.sheet_last_error = err
                db.session.commit()
            return jsonify({'success': True, 'message': _tr('تم قبول الحجز ✅ لكن حدث خطأ في Google Sheets: {p0}', p0=err),
                'booking_id': booking.id, 'new_status': 'confirmed', 'sheet_sent': False,
                'tapane_synced': tapane_synced, 'tapane_error': tapane_error, **customer,
                'external_booking_id': booking.external_booking_id, 'external_status': booking.external_status}), 200

    try:
        log_activity(action="approve_booking", entity_type="booking", entity_id=booking.id,
            title="Approved booking",
            note=f"Customer: {booking.customer_name} | Stadium: {booking.stadium.name if booking.stadium else '-'} | Date: {booking.date}",
            amount=int(booking.final_price or 0), payment_method="booking")
    except Exception as e:
        print("❌ Activity log error:", e)

    return jsonify({'success': True, 'message': f'Booking {booking.code} for {booking.customer_name} confirmed.',
        'booking_id': booking.id, 'new_status': 'confirmed', 'sheet_sent': bool(booking.sheet_sent),
        'tapane_synced': tapane_synced, 'tapane_error': tapane_error, **customer,
        'external_booking_id': booking.external_booking_id, 'external_status': booking.external_status})


@admin_bp.route('/api/booking/<int:booking_id>/reject', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def reject_booking(booking_id):
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404
    if booking.status != 'pending':
        return jsonify({'success': False, 'message': 'This booking is no longer pending.'}), 400

    data = request.json or {}
    rejection_reason = (data.get('reason') or '').strip()

    booking.status = 'cancelled'
    booking.confirmed_at = None
    if hasattr(booking, 'confirmed_by'):
        booking.confirmed_by = None
    if hasattr(booking, 'rejection_reason'):
        booking.rejection_reason = rejection_reason or None
    if rejection_reason:
        existing_notes = booking.notes or ''
        booking.notes = f"{existing_notes}\n[رفض] سبب الرفض: {rejection_reason}".strip()

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Database error: {str(e)}'}), 500

    tapane_synced, tapane_error = _sync_booking_after_admin_status_change(booking, 'cancelled')
    customer = _notify_customer(booking, 'cancelled')
    card_refund = _refund_card(booking)
    waitlist_notified = on_booking_freed(booking)

    try:
        notify_admins(title="Booking rejected ❌",
            message=f"Booking #{booking.id} rejected for {booking.customer_name}. Reason: {rejection_reason or '-'}",
            url=f"/admin/booking/{booking.id}", ntype="booking_rejected")
    except Exception as e:
        print("❌ Notification error:", e)

    try:
        log_activity(action="reject_booking", entity_type="booking", entity_id=booking.id,
            title="Rejected booking", note=f"Customer: {booking.customer_name} | Reason: {rejection_reason or '-'}",
            amount=int(booking.final_price or 0), payment_method="booking")
    except Exception as e:
        print("❌ Activity log error:", e)

    return jsonify({'success': True, 'message': f'Booking {booking.code} for {booking.customer_name} rejected.',
        'booking_id': booking.id, 'new_status': 'cancelled', 'waitlist_notified': waitlist_notified,
        'card_refund': card_refund,
        'tapane_synced': tapane_synced, 'tapane_error': tapane_error, **customer,
        'external_booking_id': booking.external_booking_id, 'external_status': booking.external_status})


# ===== MANAGE BOOKINGS =====
from sqlalchemy import or_


@admin_bp.route('/bookings')
@login_required
@permission_required('can_manage_bookings')
def manage_bookings():
    status_filter = request.args.get('status', 'all')
    stadium_filter = request.args.get('stadium', 'all')
    source_filter = request.args.get('source', 'all')
    date_filter = request.args.get('date', '').strip()
    search_q = request.args.get('q', '').strip()
    query = Booking.query

    if status_filter and status_filter != 'all':
        query = query.filter(Booking.status == status_filter)
    if stadium_filter and stadium_filter != 'all':
        try:
            query = query.filter(Booking.stadium_id == int(stadium_filter))
        except (ValueError, TypeError):
            pass
    if source_filter and source_filter != 'all':
        if source_filter in ['website', 'tapane']:
            query = query.filter(Booking.source == source_filter)

    if date_filter:
        try:
            d = datetime.strptime(date_filter, '%Y-%m-%d').date()
            query = query.filter(venue_day_filter(Booking, d, Settings.query.first()))
        except ValueError:
            pass

    if search_q:
        like = f"%{search_q}%"
        query = query.filter(or_(Booking.customer_name.ilike(like), Booking.customer_phone.ilike(like),
                                 Booking.booking_code.ilike(like)))

    bookings = query.order_by(Booking.date.desc(), Booking.created_at.desc()).all()
    stadiums = Stadium.query.all()

    return render_template('admin/bookings.html', bookings=bookings, stadiums=stadiums,
        current_status=status_filter, current_stadium=stadium_filter,
        current_source=source_filter, current_date=date_filter, current_q=search_q)


@admin_bp.route('/booking/<int:booking_id>')
@login_required
@permission_required('can_manage_bookings')
def booking_detail(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    return render_template('admin/booking_detail.html', booking=booking)


@admin_bp.route('/api/booking/<int:booking_id>/status', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def update_booking_status(booking_id):
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404

    data = request.json or {}
    new_status = (data.get('status') or '').strip().lower()
    reason = (data.get('reason') or '').strip()

    if new_status not in ['pending', 'pending_cancel', 'confirmed', 'completed', 'cancelled']:
        return jsonify({'success': False, 'message': 'Invalid status'}), 400

    old_status = booking.status
    booking.status = new_status

    if new_status == 'confirmed':
        if old_status in ['pending', 'pending_cancel']:
            booking.confirmed_at = datetime.utcnow()
            if hasattr(booking, 'confirmed_by'):
                booking.confirmed_by = current_user.id
        if old_status == 'pending_cancel':
            existing_notes = booking.notes or ''
            extra_note = '[Cancel request rejected by admin]'
            if extra_note not in existing_notes:
                booking.notes = f"{existing_notes}\n{extra_note}".strip()

    if new_status == 'pending_cancel':
        if not booking.confirmed_at:
            booking.confirmed_at = datetime.utcnow()
        if hasattr(booking, 'confirmed_by') and not getattr(booking, 'confirmed_by', None):
            booking.confirmed_by = current_user.id
        existing_notes = booking.notes or ''
        extra_note = '[Pending cancel request from Tapane]'
        if extra_note not in existing_notes:
            booking.notes = f"{existing_notes}\n{extra_note}".strip()

    if new_status == 'cancelled':
        booking.confirmed_at = None
        if hasattr(booking, 'confirmed_by'):
            booking.confirmed_by = None
        if reason:
            existing_notes = booking.notes or ''
            booking.notes = f"{existing_notes}\n[إلغاء بعد التأكيد] السبب: {reason}".strip()
        if hasattr(booking, 'rejection_reason') and reason:
            booking.rejection_reason = reason

    if new_status == 'completed':
        if not booking.confirmed_at:
            booking.confirmed_at = datetime.utcnow()
        if hasattr(booking, 'confirmed_by') and not getattr(booking, 'confirmed_by', None):
            booking.confirmed_by = current_user.id

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': f'Database error: {str(e)}'}), 500

    tapane_synced, tapane_error = _sync_booking_after_admin_status_change(booking, new_status)

    # A cancelled slot may be exactly what someone on the waitlist wants; card credit goes back.
    card_refund = _refund_card(booking) if new_status == 'cancelled' and old_status != 'cancelled' else 0
    waitlist_notified = on_booking_freed(booking) if new_status == 'cancelled' and old_status != 'cancelled' else 0

    # Tell the guest when a decision changes their booking (not for internal moves like completed).
    customer = {}
    if new_status != old_status and new_status in ('confirmed', 'cancelled') \
            and old_status in ('pending', 'confirmed', 'pending_cancel'):
        try:
            customer = _notify_customer(booking, new_status)
        except Exception as e:
            print("Customer notify error:", e)

    return jsonify({'success': True, 'message': f'Booking {booking.code} is now {new_status.replace("_", " ")}.',
        **customer, 'waitlist_notified': waitlist_notified, 'card_refund': card_refund,
        'booking_id': booking.id, 'old_status': old_status, 'new_status': new_status,
        'tapane_synced': tapane_synced, 'tapane_error': tapane_error,
        'external_booking_id': booking.external_booking_id, 'external_status': booking.external_status})


@admin_bp.route('/api/booking/<int:booking_id>', methods=['GET'])
@login_required
@permission_required('can_manage_bookings')
def get_booking_api(booking_id):
    booking = Booking.query.get_or_404(booking_id)
    return jsonify(booking.to_dict())


@admin_bp.route('/api/booking/<int:booking_id>', methods=['DELETE'])
@login_required
@permission_required('can_manage_bookings')
def delete_booking(booking_id):
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404
    try:
        held_slot = booking.status in ('pending', 'confirmed', 'pending_cancel')
        if held_slot:
            _refund_card(booking)
        from types import SimpleNamespace
        freed = SimpleNamespace(stadium_id=booking.stadium_id, date=booking.date, start_time=booking.start_time,
                                duration_hours=booking.duration_hours) if held_slot else None
        db.session.delete(booking)
        db.session.commit()
        if freed is not None:
            on_booking_freed(freed)
        return jsonify({'success': True, 'message': _tr('تم حذف الحجز بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ========================================
# COACHES
# ========================================

@admin_bp.route('/coaches')
@login_required
@permission_required('can_manage_bookings')
def manage_coaches():
    coaches = Coach.query.order_by(Coach.created_at.desc()).all()
    return render_template('admin/coaches.html', coaches=coaches)


@admin_bp.route('/coaches/add', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def add_coach():
    try:
        name = (request.form.get('name') or '').strip()
        bio = (request.form.get('bio') or '').strip() or None
        status = (request.form.get('status') or Coach.STATUS_AVAILABLE).strip()
        is_active = to_bool(request.form.get('is_active'), default=True)
        if not name:
            flash(_tr('اسم المدرب مطلوب'), 'danger')
            return redirect(url_for('admin.manage_coaches'))
        if status not in [Coach.STATUS_AVAILABLE, Coach.STATUS_COMING_SOON]:
            status = Coach.STATUS_AVAILABLE
        coach = Coach(name=name, bio=bio, status=status, is_active=is_active)
        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                coach.image = save_coach_image(file)
        db.session.add(coach)
        db.session.commit()
        try:
            log_activity(action="add_coach", entity_type="coach", entity_id=coach.id,
                title="Added coach", note=f"{coach.name} | Status: {coach.status}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تمت إضافة المدرب بنجاح ✅'), 'success')
        return redirect(url_for('admin.manage_coaches'))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_coaches'))


@admin_bp.route('/coaches/<int:coach_id>/edit', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def edit_coach(coach_id):
    coach = Coach.query.get_or_404(coach_id)
    try:
        coach.name = (request.form.get('name') or coach.name).strip()
        coach.bio = (request.form.get('bio') or '').strip() or None
        status = (request.form.get('status') or coach.status).strip()
        if status in [Coach.STATUS_AVAILABLE, Coach.STATUS_COMING_SOON]:
            coach.status = status
        coach.is_active = to_bool(request.form.get('is_active'), default=bool(coach.is_active))
        remove_image = to_bool(request.form.get('remove_image'), default=False)
        if remove_image and coach.image:
            delete_coach_image(coach.image)
            coach.image = None
        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                if coach.image:
                    delete_coach_image(coach.image)
                coach.image = save_coach_image(file)
        db.session.commit()
        try:
            log_activity(action="update_coach", entity_type="coach", entity_id=coach.id,
                title="Updated coach", note=f"{coach.name} | Status: {coach.status}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تم تحديث المدرب بنجاح ✅'), 'success')
        return redirect(url_for('admin.manage_coaches'))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_coaches'))


@admin_bp.route('/coaches/<int:coach_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def delete_coach(coach_id):
    coach = Coach.query.get_or_404(coach_id)
    try:
        cid = coach.id
        cname = coach.name
        if coach.image:
            delete_coach_image(coach.image)
        db.session.delete(coach)
        db.session.commit()
        try:
            log_activity(action="delete_coach", entity_type="coach", entity_id=cid,
                title="Deleted coach", note=cname, payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تم حذف المدرب بنجاح ✅'), 'success')
        return redirect(url_for('admin.manage_coaches'))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_coaches'))


# ========================================
# PRODUCTS
# ========================================

def _threshold(raw):
    """Per-product low-stock level: blank means 'use the venue default'."""
    if raw is None or str(raw).strip() == '':
        return None
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return None


@admin_bp.route('/products')
@login_required
@permission_required('can_manage_products')
def manage_products():
    products = Product.query.order_by(Product.created_at.desc()).all()
    categories = Category.query.filter_by(is_active=True).all()
    settings = Settings.query.first()
    low_stock_ids = {p.id for p in products if p.is_low_stock(settings)}
    return render_template('admin/products.html', products=products, categories=categories,
                           settings=settings, low_stock_ids=low_stock_ids)


@admin_bp.route('/api/product', methods=['POST'])
@login_required
@permission_required('can_manage_products')
def add_product_api():
    print(">>> add_product_api route HIT")
    try:
        name_ku = (request.form.get('name_ku') or '').strip()
        name_ar = (request.form.get('name_ar') or '').strip() or None
        name_en = (request.form.get('name_en') or '').strip() or None
        description_ku = (request.form.get('description_ku') or '').strip() or None
        description_ar = (request.form.get('description_ar') or '').strip() or None
        description_en = (request.form.get('description_en') or '').strip() or None
        cost_price = request.form.get('cost_price', 0)
        price = request.form.get('price')
        stock = request.form.get('stock', 0)
        category_id = request.form.get('category_id')
        show_in_website = to_bool(request.form.get('show_in_website'), default=False)
        show_in_pos = to_bool(request.form.get('show_in_pos'), default=False)
        is_active = to_bool(request.form.get('is_active'), default=True)

        # ✅ باركود الشركة الأصلي
        barcode_input = (request.form.get('barcode') or '').strip() or None

        if not name_ku or not price:
            return jsonify({'success': False, 'message': _tr('ناڤ و بها پێدڤینە / الاسم والسعر مطلوبان')}), 400
        try:
            cost_price_int = int(str(cost_price).replace(',', '').strip() or 0)
        except (ValueError, TypeError):
            cost_price_int = 0
        try:
            price_int = int(str(price).replace(',', '').strip() or 0)
        except (ValueError, TypeError):
            price_int = 0
        try:
            stock_int = int(str(stock).replace(',', '').strip() or 0)
        except (ValueError, TypeError):
            stock_int = 0

        product = Product(name_ku=name_ku, name_ar=name_ar, name_en=name_en,
            description_ku=description_ku, description_ar=description_ar, description_en=description_en,
            cost_price=cost_price_int, price=price_int, stock=stock_int,
            low_stock_threshold=_threshold(request.form.get('low_stock_threshold')),
            category_id=int(category_id) if category_id else None,
            show_in_website=show_in_website, show_in_pos=show_in_pos, is_active=is_active)

        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                product.image = save_product_image(file)

        db.session.add(product)
        db.session.flush()

        # ✅ إذا أدخل باركود الشركة استخدمه، وإلا ولّد تلقائي
        if barcode_input:
            product.barcode = barcode_input
        else:
            barcode_value, filename = BarcodeService.save_barcode_image(product.id, product.name_ku or product.name_ar or 'Product')
            product.barcode = barcode_value

        db.session.commit()

        try:
            log_activity(action="add_product", entity_type="product", entity_id=product.id,
                title="Added product",
                note=f"{product.name_ku or product.name_ar or product.name_en} | Cost: {product.cost_price} | Price: {product.price}",
                amount=int(product.price or 0), payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)

        if to_bool(request.form.get('print_label'), default=False):
            try:
                XPrinterService.print_barcode_label(product.id, product.name_ku or product.name_ar, product.price, product.barcode)
            except Exception as e:
                print("❌ Print error:", e)

        return jsonify({'success': True, 'message': _tr('بەرهەم ب سەرکەفتیانە هاتە زێدەکرن / تمت إضافة المنتج بنجاح'),
            'product': {'id': product.id, 'name_ku': product.name_ku, 'name_ar': product.name_ar,
                'name_en': product.name_en, 'barcode': product.barcode, 'cost_price': product.cost_price,
                'price': product.price, 'stock': product.stock, 'category_id': product.category_id,
                'image': product.image, 'show_in_website': product.show_in_website,
                'show_in_pos': product.show_in_pos, 'is_active': product.is_active}}), 201
    except Exception as e:
        db.session.rollback()
        print("❌ add_product_api ERROR:", str(e))
        return jsonify({'success': False, 'message': _tr('خەلەتی / خطأ: {p0}', p0=str(e))}), 500


@admin_bp.route('/products/add', methods=['POST'])
@login_required
@permission_required('can_manage_products')
def add_product():
    if current_user.role not in ['admin', 'super_admin']:
        flash('Unauthorized', 'danger')
        return redirect(url_for('admin.dashboard'))
    try:
        # ✅ باركود الشركة الأصلي
        barcode_input = (request.form.get('barcode') or '').strip() or None

        product = Product(
            name_ku=request.form.get('name_ku'), name_ar=request.form.get('name_ar'),
            name_en=request.form.get('name_en'), description_ku=request.form.get('description_ku'),
            description_ar=request.form.get('description_ar'), description_en=request.form.get('description_en'),
            price=int(request.form.get('price', 0)), stock=int(request.form.get('stock', 0)),
            category_id=request.form.get('category_id') or None,
            show_in_website=to_bool(request.form.get('show_in_website'), default=False),
            show_in_pos=to_bool(request.form.get('show_in_pos'), default=False))

        if 'image' in request.files:
            file = request.files['image']
            if file and file.filename and allowed_file(file.filename):
                product.image = save_product_image(file)

        db.session.add(product)
        db.session.flush()

        # ✅ إذا أدخل باركود الشركة استخدمه، وإلا ولّد تلقائي
        if barcode_input:
            product.barcode = barcode_input
        else:
            barcode_value, filename = BarcodeService.save_barcode_image(product.id, product.name_ku or 'Product')
            product.barcode = barcode_value

        db.session.commit()

        try:
            log_activity(action="add_product", entity_type="product", entity_id=product.id,
                title="Added product",
                note=f"{product.name_ku or product.name_ar or product.name_en} | Price: {product.price}",
                amount=int(product.price or 0), payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)

        if to_bool(request.form.get('print_label'), default=False):
            try:
                success, message = XPrinterService.print_barcode_label(product.id, product.name_ku or 'Product', product.price, product.barcode)
                if not success:
                    flash(_tr('هاتە زێدەکرن بەلێ چاپکرن سەرنەکەفت: {p0}', p0=message), 'warning')
                else:
                    flash(_tr('بەرهەم هاتە زێدەکرن و لێبل هاتە چاپکرن!'), 'success')
            except Exception:
                flash(_tr('بەرهەم هاتە زێدەکرن بەلێ چاپکرن سەرنەکەفت'), 'warning')
        else:
            flash(_tr('بەرهەم ب سەرکەفتیانە هاتە زێدەکرن!'), 'success')
        return redirect(url_for('admin.manage_products'))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خەلەتی: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_products'))


@admin_bp.route('/products/<int:product_id>/print-barcode')
@login_required
@permission_required('can_manage_products')
def print_product_barcode(product_id):
    if current_user.role not in ['admin', 'super_admin']:
        return jsonify({'success': False, 'message': 'Unauthorized'}), 403
    product = Product.query.get_or_404(product_id)
    if not product.barcode:
        barcode_value, filename = BarcodeService.save_barcode_image(product.id, product.name_ku or 'Product')
        product.barcode = barcode_value
        db.session.commit()
    try:
        success, message = XPrinterService.print_barcode_label(product.id, product.name_ku or 'Product', product.price, product.barcode)
        return jsonify({'success': success, 'message': message})
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/products/<int:product_id>/barcode-image')
@login_required
@permission_required('can_manage_products')
def get_barcode_image(product_id):
    product = Product.query.get_or_404(product_id)
    if not product.barcode:
        barcode_value, filename = BarcodeService.save_barcode_image(product.id, product.name_ku or 'Product')
        product.barcode = barcode_value
        db.session.commit()
    try:
        barcode_value, image_bytes = BarcodeService.generate_barcode(product.id, product.name_ku or 'Product')
        return send_file(io.BytesIO(image_bytes), mimetype='image/png', as_attachment=False)
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@admin_bp.route('/api/product/<int:product_id>', methods=['PUT', 'POST'])
@login_required
@permission_required('can_manage_products')
def update_product(product_id):
    product = Product.query.get(product_id)
    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود')}), 404
    try:
        if request.form:
            if 'name_ku' in request.form: product.name_ku = (request.form.get('name_ku') or '').strip()
            if 'name_ar' in request.form: product.name_ar = (request.form.get('name_ar') or '').strip() or None
            if 'name_en' in request.form: product.name_en = (request.form.get('name_en') or '').strip() or None
            if 'description_ku' in request.form: product.description_ku = (request.form.get('description_ku') or '').strip() or None
            if 'description_ar' in request.form: product.description_ar = (request.form.get('description_ar') or '').strip() or None
            if 'description_en' in request.form: product.description_en = (request.form.get('description_en') or '').strip() or None
            if 'category_id' in request.form:
                try:
                    product.category_id = int(request.form.get('category_id')) if request.form.get('category_id') else None
                except (ValueError, TypeError):
                    product.category_id = None
            if 'cost_price' in request.form:
                try: product.cost_price = int(request.form.get('cost_price') or 0)
                except (ValueError, TypeError): pass
            if 'price' in request.form:
                try: product.price = int(request.form.get('price') or 0)
                except (ValueError, TypeError): pass
            if 'low_stock_threshold' in request.form:
                product.low_stock_threshold = _threshold(request.form.get('low_stock_threshold'))
            if 'stock' in request.form:
                stock_raw = request.form.get('stock')
                if stock_raw is not None and str(stock_raw).strip() != "":
                    try: product.stock = int(stock_raw)
                    except (ValueError, TypeError): pass
            product.is_active = to_bool(request.form.get('is_active'), default=bool(product.is_active))
            product.show_in_website = to_bool(request.form.get('show_in_website'), default=bool(product.show_in_website))
            product.show_in_pos = to_bool(request.form.get('show_in_pos'), default=bool(product.show_in_pos))

            # ✅ تحقق من تكرار الباركود قبل الحفظ
            if 'barcode' in request.form:
                new_barcode = (request.form.get('barcode') or '').strip() or None
                if new_barcode:
                    existing = Product.query.filter_by(barcode=new_barcode).first()
                    if existing and existing.id != product_id:
                        return jsonify({
                            'success': False,
                            'message': _tr('هذا الباركود مستخدم مسبقاً في منتج: {p0}', p0=existing.name_ku or existing.name_ar or "#" + str(existing.id))
                        }), 409
                product.barcode = new_barcode

            if 'image' in request.files:
                file = request.files['image']
                if file and file.filename and allowed_file(file.filename):
                    if product.image:
                        old_image_path = os.path.join(UPLOAD_FOLDER, product.image)
                        if os.path.exists(old_image_path):
                            try: os.remove(old_image_path)
                            except Exception: pass
                    product.image = save_product_image(file)

        elif request.is_json:
            data = request.json or {}
            if 'name_ku' in data: product.name_ku = (data.get('name_ku') or '').strip()
            if 'name_ar' in data: product.name_ar = (data.get('name_ar') or '').strip() or None
            if 'name_en' in data: product.name_en = (data.get('name_en') or '').strip() or None
            if 'description_ku' in data: product.description_ku = (data.get('description_ku') or '').strip() or None
            if 'description_ar' in data: product.description_ar = (data.get('description_ar') or '').strip() or None
            if 'description_en' in data: product.description_en = (data.get('description_en') or '').strip() or None
            if 'category_id' in data: product.category_id = data.get('category_id')
            if 'cost_price' in data:
                try: product.cost_price = int(data.get('cost_price') or 0)
                except (ValueError, TypeError): pass
            if 'price' in data:
                try: product.price = int(data.get('price') or 0)
                except (ValueError, TypeError): pass
            if 'stock' in data:
                try: product.stock = int(data.get('stock'))
                except (ValueError, TypeError): pass
            if 'low_stock_threshold' in data:
                product.low_stock_threshold = _threshold(data.get('low_stock_threshold'))
            if 'is_active' in data: product.is_active = bool(data.get('is_active'))
            if 'show_in_website' in data: product.show_in_website = bool(data.get('show_in_website'))
            if 'show_in_pos' in data: product.show_in_pos = bool(data.get('show_in_pos'))

            # ✅ تحقق من تكرار الباركود قبل الحفظ
            if 'barcode' in data:
                new_barcode = (data.get('barcode') or '').strip() or None
                if new_barcode:
                    existing = Product.query.filter_by(barcode=new_barcode).first()
                    if existing and existing.id != product_id:
                        return jsonify({
                            'success': False,
                            'message': _tr('هذا الباركود مستخدم مسبقاً في منتج: {p0}', p0=existing.name_ku or existing.name_ar or "#" + str(existing.id))
                        }), 409
                product.barcode = new_barcode

        db.session.commit()
        return jsonify({'success': True, 'message': _tr('تم تحديث المنتج بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500

from sqlalchemy import text


@admin_bp.route('/api/product/<int:product_id>/delete', methods=['DELETE', 'POST'])
@login_required
@permission_required('can_manage_products')
def delete_product(product_id):
    print("🔥 DELETE HIT product_id =", product_id)
    product = Product.query.get(product_id)
    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود')}), 404
    try:
        db.session.execute(text('DELETE FROM order_item WHERE product_id = :pid'), {'pid': product_id})
        try:
            db.session.execute(text('DELETE FROM pos_order_item WHERE product_id = :pid'), {'pid': product_id})
        except Exception as e:
            print("⚠️ pos_order_item skip:", e)
        if product.image:
            image_path = os.path.join(UPLOAD_FOLDER, product.image)
            if os.path.exists(image_path):
                try: os.remove(image_path)
                except Exception: pass
        db.session.delete(product)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Deleted ✅'})
    except Exception as e:
        db.session.rollback()
        print("❌ delete error:", e)
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/order/<int:order_id>', methods=['GET'])
@login_required
@permission_required('can_manage_orders')
def get_order_api(order_id):
    order = Order.query.get_or_404(order_id)
    return jsonify(order.to_dict())


@admin_bp.route('/api/product/<int:product_id>/toggle', methods=['POST'])
@login_required
@permission_required('can_manage_products')
def toggle_product(product_id):
    product = Product.query.get(product_id)
    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود')}), 404
    product.is_active = not product.is_active
    db.session.commit()
    status = _tr('مفعل') if product.is_active else _tr('معطل')
    return jsonify({'success': True, 'message': _tr('تم تحديث المنتج: {p0}', p0=status), 'is_active': product.is_active})


@admin_bp.route('/print-barcodes')
@login_required
@permission_required('can_manage_products')
def print_barcodes():
    products = Product.query.filter_by(is_active=True).order_by(Product.name_ku).all()
    categories = Category.query.filter_by(is_active=True).all()
    return render_template('admin/print_barcodes.html', products=products, categories=categories)


@admin_bp.route('/api/product/<int:product_id>/regenerate-barcode', methods=['POST'])
@login_required
@permission_required('can_manage_products')
def regenerate_barcode(product_id):
    product = Product.query.get(product_id)
    if not product:
        return jsonify({'success': False, 'message': _tr('المنتج غير موجود')}), 404
    new_barcode = generate_product_barcode()
    while Product.query.filter_by(barcode=new_barcode).first():
        new_barcode = generate_product_barcode()
    product.barcode = new_barcode
    db.session.commit()
    return jsonify({'success': True, 'message': _tr('تم توليد باركود جديد'), 'barcode': new_barcode})


# ========================================
# CATEGORIES
# ========================================

@admin_bp.route('/categories')
@login_required
@permission_required('can_manage_products')
def manage_categories():
    categories = Category.query.order_by(Category.created_at.desc()).all()
    return render_template('admin/categories.html', categories=categories)


@admin_bp.route('/api/category', methods=['POST'])
@login_required
@permission_required('can_manage_products')
def add_category():
    data = request.get_json() or {}
    name_ku = (data.get('name_ku') or '').strip()
    if not name_ku:
        return jsonify({'success': False, 'message': _tr('ناڤێ پۆلێ (کوردی) پێدڤییە')}), 400
    existing = Category.query.filter(func.lower(func.trim(Category.name_ku)) == name_ku.lower()).first()
    if existing:
        return jsonify({'success': False, 'message': _tr('ئەڤ پۆلە بەری نوکە هاتییە تۆمارکرن')}), 409
    try:
        category = Category(name_ku=data.get('name_ku'), name_ar=data.get('name_ar') or None,
            name_en=data.get('name_en') or None, description_ku=data.get('description_ku') or None,
            description_ar=data.get('description_ar') or None, description_en=data.get('description_en') or None,
            is_active=True, show_on_website=bool(data.get('show_on_website', True)), show_on_pos=bool(data.get('show_on_pos', True)))
        db.session.add(category)
        db.session.commit()
        try:
            log_activity(action="add_category", entity_type="category", entity_id=category.id,
                title="Added category", note=f"{category.name_ku or category.name_ar or category.name_en}", payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('پۆل ب سەرکەفتیانە هاتە زێدەکرن'),
            'category_id': category.id, 'category': category.to_dict()}), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/category/<int:category_id>', methods=['PUT'])
@login_required
@permission_required('can_manage_products')
def update_category(category_id):
    category = Category.query.get(category_id)
    if not category:
        return jsonify({'success': False, 'message': _tr('التصنيف غير موجود')}), 404
    data = request.get_json() or {}
    try:
        if 'name_ku' in data: category.name_ku = data['name_ku']
        if 'name_ar' in data: category.name_ar = data['name_ar'] or None
        if 'name_en' in data: category.name_en = data['name_en'] or None
        if 'description_ku' in data: category.description_ku = data['description_ku'] or None
        if 'description_ar' in data: category.description_ar = data['description_ar'] or None
        if 'description_en' in data: category.description_en = data['description_en'] or None
        if 'is_active' in data: category.is_active = bool(data['is_active'])
        if 'show_on_website' in data: category.show_on_website = bool(data['show_on_website'])
        if 'show_on_pos' in data: category.show_on_pos = bool(data['show_on_pos'])
        db.session.commit()
        try:
            log_activity(action="update_category", entity_type="category", entity_id=category.id,
                title="Updated category", note=f"{category.name_ku or category.name_ar or category.name_en}", payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم تحديث التصنيف بنجاح'), 'category': category.to_dict()})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/category/<int:category_id>', methods=['DELETE'])
@login_required
@permission_required('can_manage_products')
def delete_category(category_id):
    category = Category.query.get(category_id)
    if not category:
        return jsonify({'success': False, 'message': _tr('التصنيف غير موجود')}), 404
    if getattr(category, 'products', None) and category.products:
        return jsonify({'success': False, 'message': _tr('لا يمكن حذف تصنيف يحتوي على منتجات')}), 409
    try:
        cid = category.id
        cname = category.name_ku or category.name_ar or category.name_en
        db.session.delete(category)
        db.session.commit()
        try:
            log_activity(action="delete_category", entity_type="category", entity_id=cid,
                title="Deleted category", note=f"{cname}", payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم حذف التصنيف بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ========================================
# ORDERS
# ========================================

@admin_bp.route('/orders')
@login_required
@permission_required('can_manage_orders')
def manage_orders():
    status_filter = request.args.get('status', 'all')
    delivery_filter = request.args.get('delivery', 'all')
    date_filter = (request.args.get('date') or '').strip()
    q = (request.args.get('q') or '').strip()
    query = Order.query
    if status_filter and status_filter != 'all':
        query = query.filter(Order.status == status_filter)
    if delivery_filter and delivery_filter != 'all':
        query = query.filter(Order.delivery_method == delivery_filter)
    if date_filter:
        try:
            d = datetime.strptime(date_filter, '%Y-%m-%d').date()
            start_dt = datetime.combine(d, datetime.min.time())
            end_dt = start_dt + timedelta(days=1)
            query = query.filter(Order.created_at >= start_dt, Order.created_at < end_dt)
        except ValueError:
            pass
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Order.customer_name.ilike(like), Order.customer_phone.ilike(like)))
    orders = query.order_by(Order.created_at.desc()).all()
    return render_template('admin/orders.html', orders=orders, current_status=status_filter,
        current_delivery=delivery_filter, current_date=date_filter, current_q=q)


@admin_bp.route('/order/<int:order_id>')
@login_required
@permission_required('can_manage_orders')
def order_detail(order_id):
    order = Order.query.get_or_404(order_id)
    return render_template('admin/order_detail.html', order=order)


@admin_bp.route('/api/order/<int:order_id>/status', methods=['POST'])
@login_required
@permission_required('can_manage_orders')
def update_order_status(order_id):
    order = Order.query.get(order_id)
    if not order:
        return jsonify({'success': False, 'message': _tr('الطلب غير موجود')}), 404
    data = request.json or {}
    new_status = (data.get('status') or '').strip()
    if new_status not in ['pending', 'confirmed', 'processing', 'delivered', 'cancelled']:
        return jsonify({'success': False, 'message': _tr('حالة غير صالحة')}), 400
    old_status = order.status
    if new_status == 'cancelled' and old_status != 'cancelled':
        for item in order.items:
            if item.product and hasattr(item.product, "stock") and item.product.stock is not None:
                item.product.stock += int(item.quantity or 0)
    order.status = new_status
    db.session.commit()
    try:
        if new_status == 'confirmed' and old_status != 'confirmed':
            notify_admins(title="Order confirmed ✅",
                message=f"Order #{order.id} confirmed for {order.customer_name} ({order.customer_phone})",
                url=f"/admin/order/{order.id}", ntype="order_confirmed")
        elif new_status == 'cancelled' and old_status != 'cancelled':
            notify_admins(title="Order cancelled ❌",
                message=f"Order #{order.id} cancelled for {order.customer_name} ({order.customer_phone})",
                url=f"/admin/order/{order.id}", ntype="order_cancelled")
    except Exception as e:
        print("❌ Notification error:", e)
    if new_status == 'confirmed' and old_status != 'confirmed':
        sheet_already_sent = bool(getattr(order, "sheet_sent", False))
        if not sheet_already_sent:
            try:
                items_list = []
                for it in (order.items or []):
                    pname = "-"
                    try:
                        if it.product:
                            if hasattr(it.product, "get_name"):
                                pname = it.product.get_name('ku')
                            else:
                                pname = getattr(it.product, "name_ku", getattr(it.product, "name_ar", getattr(it.product, "name_en", "Product")))
                    except Exception:
                        pass
                    items_list.append(f"{pname} x{int(it.quantity or 0)}")
                items_str = " | ".join(items_list)
                from app.services.google_sheets import send_order_to_sheet
                send_order_to_sheet(order, items_str)
                if hasattr(order, "sheet_sent"): order.sheet_sent = True
                if hasattr(order, "sheet_sent_at"): order.sheet_sent_at = datetime.utcnow()
                if hasattr(order, "sheet_last_error"): order.sheet_last_error = None
                db.session.commit()
            except Exception as e:
                print("❌ Google Sheets error:", e)
                if hasattr(order, "sheet_last_error"):
                    order.sheet_last_error = str(e)
                    db.session.commit()
    try:
        log_activity(action="update_order_status", entity_type="order", entity_id=order.id,
            title="Order status changed", note=f"Old: {old_status} → New: {new_status}",
            amount=int(order.total_price or 0), payment_method="store")
    except Exception as e:
        print("❌ Activity log error:", e)
    return jsonify({'success': True, 'message': _tr('تم تحديث الطلب بنجاح'), 'new_status': new_status})


@admin_bp.route('/api/order/<int:order_id>', methods=['DELETE'])
@login_required
@permission_required('can_manage_orders')
def delete_order(order_id):
    order = Order.query.get(order_id)
    if not order:
        return jsonify({'success': False, 'message': _tr('الطلب غير موجود')}), 404
    try:
        if order.status != 'cancelled':
            for item in order.items:
                if item.product:
                    item.product.stock += item.quantity
        oid = order.id
        total = int(order.total_price or 0)
        OrderItem.query.filter_by(order_id=order_id).delete()
        db.session.delete(order)
        db.session.commit()
        try:
            log_activity(action="delete_order", entity_type="order", entity_id=oid,
                title="Deleted order", note="Order deleted from admin", amount=total, payment_method="store")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم حذف الطلب بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ========================================
# STADIUMS
# ========================================

@admin_bp.route('/stadiums')
@login_required
@permission_required('can_manage_stadiums')
def manage_stadiums():
    stadiums = Stadium.query.order_by(Stadium.sort_order, Stadium.id).all()
    return render_template('admin/stadiums.html', stadiums=stadiums)


@admin_bp.route('/api/stadium', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def add_stadium():
    data = request.json or {}
    if Stadium.query.filter_by(name=data.get('name')).first():
        return jsonify({'success': False, 'message': _tr('اسم الملعب موجود مسبقاً')}), 409
    try:
        stadium = Stadium(name=(data.get('name') or '').strip(), description=data.get('description'),
            location=data.get('location'), price_per_hour=float(data.get('price_per_hour') or 40000),
            image_url=data.get('image_url'), is_active=to_bool(data.get('is_active'), True),
            court_type=data.get('court_type') or 'indoor', features=data.get('features'),
            sort_order=int(data.get('sort_order') or 0),
            show_in_pos=to_bool(data.get('show_in_pos'), True),
            show_in_booking=to_bool(data.get('show_in_booking'), True))
        if not stadium.name:
            return jsonify({'success': False, 'message': 'Court name is required'}), 400
        db.session.add(stadium)
        db.session.commit()
        try:
            log_activity(action="add_stadium", entity_type="stadium", entity_id=stadium.id,
                title="Added stadium", note=f"{stadium.name}", payment_method="booking")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم إضافة الملعب بنجاح'), 'stadium': stadium.to_dict()}), 201
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/stadium/<int:stadium_id>', methods=['PUT'])
@login_required
@permission_required('can_manage_stadiums')
def update_stadium(stadium_id):
    stadium = Stadium.query.get(stadium_id)
    if not stadium:
        return jsonify({'success': False, 'message': _tr('الملعب غير موجود')}), 404
    data = request.json or {}
    try:
        if 'name' in data: stadium.name = data['name']
        if 'description' in data: stadium.description = data['description']
        if 'location' in data: stadium.location = data['location']
        if 'price_per_hour' in data: stadium.price_per_hour = float(data['price_per_hour'])
        if 'is_active' in data: stadium.is_active = data['is_active']
        if 'image_url' in data: stadium.image_url = data['image_url']
        if 'show_in_pos' in data: stadium.show_in_pos = bool(data['show_in_pos'])  # ✅
        if 'show_in_booking' in data: stadium.show_in_booking = bool(data['show_in_booking'])  # ✅
        if 'court_type' in data: stadium.court_type = data['court_type'] or 'indoor'
        if 'features' in data: stadium.features = data['features']
        if 'sort_order' in data: stadium.sort_order = int(data['sort_order'] or 0)
        db.session.commit()
        try:
            log_activity(action="update_stadium", entity_type="stadium", entity_id=stadium.id,
                title="Updated stadium", note=f"{stadium.name} | Active: {stadium.is_active}", payment_method="booking")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم تحديث الملعب بنجاح'), 'stadium': stadium.to_dict()})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/stadium/<int:stadium_id>/image', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def upload_stadium_image(stadium_id):
    """Upload a court photo; stored as optimised WebP under static/uploads/courts."""
    stadium = Stadium.query.get_or_404(stadium_id)
    file = request.files.get('image')
    if not file or not file.filename or not allowed_file(file.filename):
        return jsonify({'success': False, 'message': 'Choose a JPG, PNG or WebP image'}), 400
    folder = os.path.join('app', 'static', 'uploads', 'courts')
    os.makedirs(folder, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d%H%M%S')
    raw_path = os.path.join(folder, f'{stamp}_{secure_filename(file.filename)}')
    file.save(raw_path)
    final_name = os.path.basename(raw_path)
    if compress_product_image:
        try:
            out = os.path.splitext(raw_path)[0] + '.webp'
            compress_product_image(raw_path, out, max_size=(1800, 1800), quality=80, to_webp=True)
            if os.path.abspath(out) != os.path.abspath(raw_path) and os.path.exists(raw_path):
                os.remove(raw_path)
            final_name = os.path.basename(out)
        except Exception as e:
            print('Court image compression skipped:', e)
    stadium.image_url = f'/static/uploads/courts/{final_name}'
    db.session.commit()
    return jsonify({'success': True, 'image_url': stadium.image_url})


@admin_bp.route('/api/stadium/<int:stadium_id>', methods=['DELETE'])
@login_required
@permission_required('can_manage_stadiums')
def delete_stadium(stadium_id):
    stadium = Stadium.query.get(stadium_id)
    if not stadium:
        return jsonify({'success': False, 'message': _tr('الملعب غير موجود')}), 404
    if getattr(stadium, 'bookings', None) and stadium.bookings:
        return jsonify({'success': False, 'message': _tr('لا يمكن حذف ملعب لديه حجوزات')}), 409
    try:
        sid = stadium.id
        sname = stadium.name
        db.session.delete(stadium)
        db.session.commit()
        try:
            log_activity(action="delete_stadium", entity_type="stadium", entity_id=sid,
                title="Deleted stadium", note=sname, payment_method="booking")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': _tr('تم حذف الملعب بنجاح')})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


# ========================================
# GAMING STATIONS
# ========================================

@admin_bp.route('/gaming-stations')
@login_required
@permission_required('can_manage_stadiums')
def manage_gaming_stations():
    stations = GamingStation.query.order_by(GamingStation.station_type.asc(), GamingStation.id.asc()).all()
    return render_template('admin/gaming_stations.html', stations=stations)


@admin_bp.route('/gaming-stations/add', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def add_gaming_station():
    name = (request.form.get('name') or '').strip()
    station_type = request.form.get('station_type', 'PC')
    price = float(request.form.get('price_per_hour') or 0)
    if not name:
        flash(_tr('الاسم مطلوب'), 'error')
        return redirect(url_for('admin.manage_gaming_stations'))
    station = GamingStation(name=name, station_type=station_type, price_per_hour=price, is_active=True)
    db.session.add(station)
    db.session.commit()
    flash(_tr('تمت إضافة {p0} ✅', p0=name), 'success')
    return redirect(url_for('admin.manage_gaming_stations'))


@admin_bp.route('/gaming-stations/<int:station_id>/edit', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def edit_gaming_station(station_id):
    station = GamingStation.query.get_or_404(station_id)
    station.name = (request.form.get('name') or station.name).strip()
    station.station_type = request.form.get('station_type', station.station_type)
    station.price_per_hour = float(request.form.get('price_per_hour') or 0)
    station.is_active = bool(request.form.get('is_active'))
    db.session.commit()
    flash(_tr('تم تحديث المحطة ✅'), 'success')
    return redirect(url_for('admin.manage_gaming_stations'))


@admin_bp.route('/gaming-stations/<int:station_id>/toggle', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def toggle_gaming_station(station_id):
    station = GamingStation.query.get_or_404(station_id)
    station.is_active = not station.is_active
    db.session.commit()
    flash((_tr('تم تفعيل') if station.is_active else _tr('تم تعطيل')) + ' ' + station.name, 'success')
    return redirect(url_for('admin.manage_gaming_stations'))


@admin_bp.route('/gaming-stations/<int:station_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_stadiums')
def delete_gaming_station(station_id):
    station = GamingStation.query.get_or_404(station_id)
    name = station.name
    db.session.delete(station)
    db.session.commit()
    flash(_tr('تم حذف {p0}', p0=name), 'success')
    return redirect(url_for('admin.manage_gaming_stations'))


# ========================================
# GAMING BOOKINGS
# ========================================

@admin_bp.route('/gaming-bookings')
@login_required
@permission_required('can_manage_bookings')
def manage_gaming_bookings():
    status_filter = request.args.get('status', '')
    query = GamingBooking.query.order_by(GamingBooking.created_at.desc())
    if status_filter:
        query = query.filter_by(status=status_filter)
    bookings = query.all()
    return render_template('admin/gaming_bookings.html', bookings=bookings, status_filter=status_filter)


@admin_bp.route('/gaming-bookings/<int:booking_id>/confirm', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def confirm_gaming_booking(booking_id):
    b = GamingBooking.query.get_or_404(booking_id)
    b.status = 'confirmed'
    db.session.commit()
    flash(f'Booking #{b.id} confirmed', 'success')
    return redirect(url_for('admin.manage_gaming_bookings'))


@admin_bp.route('/gaming-bookings/<int:booking_id>/cancel', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def cancel_gaming_booking(booking_id):
    b = GamingBooking.query.get_or_404(booking_id)
    b.status = 'cancelled'
    db.session.commit()
    flash(f'Booking #{b.id} cancelled', 'success')
    return redirect(url_for('admin.manage_gaming_bookings'))


# ========================================
# PWA PUSH NOTIFICATIONS
# ========================================

@admin_bp.route('/push/vapid-key')
@login_required
def push_vapid_key():
    try:
        key = get_vapid_public_key()
        return jsonify({'success': True, 'key': key})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@admin_bp.route('/push/subscribe', methods=['POST'])
@login_required
def push_subscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    p256dh = data.get('p256dh')
    auth = data.get('auth')
    if not (endpoint and p256dh and auth):
        return jsonify({'success': False, 'error': 'Missing fields'}), 400
    existing = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if existing:
        existing.p256dh = p256dh
        existing.auth = auth
    else:
        db.session.add(PushSubscription(endpoint=endpoint, p256dh=p256dh, auth=auth))
    db.session.commit()
    return jsonify({'success': True})


@admin_bp.route('/push/unsubscribe', methods=['POST'])
@login_required
def push_unsubscribe():
    data = request.get_json(silent=True) or {}
    endpoint = data.get('endpoint')
    if endpoint:
        PushSubscription.query.filter_by(endpoint=endpoint).delete()
        db.session.commit()
    return jsonify({'success': True})


# ========================================
# SETTINGS
# ========================================

_SETTINGS_INT = ('opening_hour', 'closing_hour', 'price_per_hour', 'discount_percentage', 'low_stock_threshold',
                 'loyalty_court_target', 'loyalty_lounge_spend', 'loyalty_lounge_target', 'loyalty_lounge_reward',
                 'discount_amount', 'discount_start_hour', 'discount_end_hour')
_SETTINGS_TEXT = ('site_name', 'tagline', 'phone', 'whatsapp', 'email', 'address', 'map_url',
                  'facebook_url', 'instagram_url', 'twitter_url', 'tiktok_url')


def _apply_settings(settings, data, from_form=False):
    """Copy known fields from form/JSON onto the Settings row (validated)."""
    from app.models.settings import MODULES
    for key in _SETTINGS_INT:
        if data.get(key) not in (None, ''):
            try:
                val = int(float(data.get(key)))
            except (TypeError, ValueError):
                continue
            if key.endswith('_hour'):
                val %= 24
            if key == 'discount_percentage':
                val = max(0, min(100, val))
            setattr(settings, key, max(0, val))
    for key in _SETTINGS_TEXT:
        if key in data:
            val = str(data.get(key) or '').strip()
            setattr(settings, key, val or (None if key != 'site_name' else 'Alpago'))
    # Loyalty switches (checkboxes): only when the loyalty block was on the submitted form.
    if not from_form or data.get('loyalty_section'):
        for key in ('loyalty_court_on', 'loyalty_lounge_on', 'member_online_booking'):
            if from_form:
                setattr(settings, key, data.get(key) in ('on', '1', 'true', 'yes'))
            elif key in data:
                setattr(settings, key, to_bool(data.get(key)))
    for key in ('loyalty_court_target', 'loyalty_lounge_target', 'loyalty_lounge_spend'):
        if (getattr(settings, key, None) or 0) < 1:
            setattr(settings, key, {'loyalty_court_target': 5, 'loyalty_lounge_target': 5, 'loyalty_lounge_spend': 20000}[key])
    # Monthly report: switch + recipients (only when that block was on the submitted form).
    if not from_form or data.get('report_section'):
        if from_form:
            settings.monthly_report_on = data.get('monthly_report_on') in ('on', '1', 'true', 'yes')
        elif 'monthly_report_on' in data:
            settings.monthly_report_on = to_bool(data.get('monthly_report_on'))
        if 'report_emails' in data:
            from app.services.monthly_report import recipients
            from app.models.settings import Settings as _S
            settings.report_emails = ', '.join(recipients(_S(report_emails=str(data.get('report_emails') or '')))) or None
    # Modules: a form posts only checked boxes, so a section marker tells us the block was submitted.
    if not from_form or data.get('modules_section'):
        for key, col in MODULES.items():
            field = f'module_{key}'
            if from_form:
                setattr(settings, col, data.get(field) in ('on', '1', 'true', 'yes'))
            elif field in data:
                setattr(settings, col, to_bool(data.get(field)))


@admin_bp.route('/settings', methods=['GET', 'POST'])
@login_required
@permission_required('can_manage_settings')
def manage_settings():
    settings = Settings.query.first()
    if not settings:
        settings = Settings()
        db.session.add(settings)
        db.session.commit()
    if request.method == 'POST':
        try:
            data = request.get_json(silent=True) if request.is_json else request.form
            _apply_settings(settings, data or {}, from_form=not request.is_json)
            db.session.commit()
            try:
                log_activity(action="update_settings", entity_type="settings",
                    entity_id=getattr(settings, "id", None), title="Updated settings",
                    note="Admin updated system settings", payment_method="system")
            except Exception as e:
                print("❌ Activity log error:", e)
            if request.is_json:
                return jsonify({'success': True, 'message': 'Saved'}), 200
            flash('Settings saved.', 'success')
            return redirect(url_for('admin.manage_settings'))
        except Exception as e:
            db.session.rollback()
            if request.is_json:
                return jsonify({'success': False, 'message': str(e)}), 500
            flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
            return redirect(url_for('admin.manage_settings'))
    from app.services.monthly_report import smtp_config, previous_month
    py, pm = previous_month()
    return render_template('admin/settings.html', settings=settings, smtp_ready=bool(smtp_config()),
                           report_last_month=f'{py}-{pm:02d}', report_last_label=date(py, pm, 1).strftime('%B %Y'))


# ========================================
# USERS
# ========================================
PERMISSION_FIELDS = ['can_access_dashboard', 'can_manage_bookings', 'can_use_pos', 'can_manage_products', 'can_manage_members',
                     'can_manage_orders', 'can_manage_stadiums', 'can_view_reports', 'can_manage_settings']

@admin_bp.route('/users')
@login_required
@super_admin_required
def manage_users():
    users = User.query.order_by(User.created_at.desc()).all()
    return render_template('admin/users.html', users=users)


@admin_bp.route('/users/add', methods=['POST'])
@login_required
@super_admin_required
def add_user_form():
    username = request.form.get('username')
    password = request.form.get('password')
    role = request.form.get('role', 'admin')
    if not username or not password:
        flash('Username and password are required', 'danger')
        return redirect(url_for('admin.manage_users'))
    if User.query.filter_by(username=username).first():
        flash('Username already exists', 'danger')
        return redirect(url_for('admin.manage_users'))
    try:
        user = User(username=username, email=f"{username}@alpago.local", role=role, is_active=True,
            can_manage_bookings=request.form.get('can_manage_bookings') == 'on',
            can_manage_products=request.form.get('can_manage_products') == 'on',
            can_manage_orders=request.form.get('can_manage_orders') == 'on',
            can_manage_stadiums=request.form.get('can_manage_stadiums') == 'on',
            can_manage_settings=request.form.get('can_manage_settings') == 'on',
            can_view_reports=request.form.get('can_view_reports') == 'on',
            can_access_dashboard=request.form.get('can_access_dashboard') == 'on',
            can_use_pos=request.form.get('can_use_pos') == 'on')
        if role not in User.ROLES:
            user.role = User.ROLE_ADMIN
        user.sync_role_flags()
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        try:
            log_activity(action="add_user", entity_type="user", entity_id=user.id,
                title="Created user", note=f"Username: {user.username} | Role: {user.role}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(f'User {username} created successfully!', 'success')
        return redirect(url_for('admin.manage_users'))
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
        return redirect(url_for('admin.manage_users'))


@admin_bp.route('/users/edit/<int:user_id>', methods=['POST'])
@login_required
@super_admin_required
def edit_user(user_id):
    user = User.query.get_or_404(user_id)
    username = request.form.get('username')
    role = request.form.get('role')
    password = request.form.get('password')
    if not username:
        flash('Username is required', 'danger')
        return redirect(url_for('admin.manage_users'))
    try:
        if user.username != username:
            user.email = f"{username}@alpago.local"
        user.username = username
        if user.id != current_user.id and role:
            user.role = role
        if password:
            user.set_password(password)
        user.can_manage_bookings = request.form.get('can_manage_bookings') == 'on'
        user.can_manage_products = request.form.get('can_manage_products') == 'on'
        user.can_manage_orders = request.form.get('can_manage_orders') == 'on'
        user.can_manage_stadiums = request.form.get('can_manage_stadiums') == 'on'
        user.can_manage_settings = request.form.get('can_manage_settings') == 'on'
        user.can_view_reports = request.form.get('can_view_reports') == 'on'
        user.can_access_dashboard = request.form.get('can_access_dashboard') == 'on'
        user.can_use_pos = request.form.get('can_use_pos') == 'on'
        if user.role not in User.ROLES:
            user.role = User.ROLE_ADMIN
        user.sync_role_flags()
        db.session.commit()
        try:
            log_activity(action="update_user", entity_type="user", entity_id=user.id,
                title="Updated user", note=f"Username: {user.username} | Role: {user.role}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(f'User {username} updated successfully!', 'success')
        return redirect(url_for('admin.manage_users'))
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
        return redirect(url_for('admin.manage_users'))


@admin_bp.route('/users/delete/<int:user_id>', methods=['POST'])
@login_required
@super_admin_required
def delete_user_form(user_id):
    if user_id == current_user.id:
        flash('You cannot delete yourself!', 'danger')
        return redirect(url_for('admin.manage_users'))
    user = User.query.get_or_404(user_id)
    username = user.username
    try:
        db.session.delete(user)
        db.session.commit()
        try:
            log_activity(action="delete_user", entity_type="user", entity_id=user_id,
                title="Deleted user", note=f"Username: {username}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(f'User {username} deleted successfully!', 'success')
        return redirect(url_for('admin.manage_users'))
    except Exception as e:
        db.session.rollback()
        flash(f'Error: {str(e)}', 'danger')
        return redirect(url_for('admin.manage_users'))


@admin_bp.route('/api/user', methods=['POST'])
@login_required
@super_admin_required
def add_user():
    data = request.json or {}
    if not data.get('username') or not data.get('password'):
        return jsonify({'success': False, 'message': 'Username and password required'}), 400
    if User.query.filter_by(username=data['username']).first():
        return jsonify({'success': False, 'message': 'Username already exists'}), 409
    try:
        user = User(username=data['username'], email=f"{data['username']}@alpago.local",
            role=data.get('role', 'admin'), is_active=True,
            can_manage_bookings=data.get('can_manage_bookings', False),
            can_manage_products=data.get('can_manage_products', False),
            can_manage_orders=data.get('can_manage_orders', False),
            can_manage_stadiums=data.get('can_manage_stadiums', False),
            can_manage_settings=data.get('can_manage_settings', False),
            can_view_reports=data.get('can_view_reports', False),
            can_access_dashboard=data.get('can_access_dashboard', False),
            can_use_pos=data.get('can_use_pos', True))
        if user.role not in User.ROLES:
            user.role = User.ROLE_ADMIN
        user.sync_role_flags()
        user.set_password(data['password'])
        db.session.add(user)
        db.session.commit()
        try:
            log_activity(action="add_user", entity_type="user", entity_id=user.id,
                title="Created user", note=f"Username: {user.username} | Role: {user.role}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': 'User created successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/user/<int:user_id>', methods=['PUT'])
@login_required
@super_admin_required
def update_user(user_id):
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    data = request.json or {}
    try:
        if data.get('username'):
            if user.username != data['username']:
                user.email = f"{data['username']}@alpago.local"
            user.username = data['username']
        if data.get('password'): user.set_password(data['password'])
        if user.id != current_user.id and 'role' in data: user.role = data['role']
        if 'is_active' in data: user.is_active = bool(data['is_active'])
        for perm in PERMISSION_FIELDS:
            if perm in data: setattr(user, perm, bool(data[perm]))
        if user.role not in User.ROLES:
            user.role = User.ROLE_ADMIN
        user.sync_role_flags()
        db.session.commit()
        try:
            log_activity(action="update_user", entity_type="user", entity_id=user.id,
                title="Updated user", note=f"Username: {user.username} | Active: {user.is_active} | Role: {user.role}",
                payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': 'User updated successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/user/<int:user_id>/toggle', methods=['POST'])
@login_required
@super_admin_required
def toggle_user(user_id):
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    if user.id == current_user.id:
        return jsonify({'success': False, 'message': 'Cannot deactivate yourself'}), 403
    try:
        user.is_active = not user.is_active
        db.session.commit()
        try:
            log_activity(action="toggle_user", entity_type="user", entity_id=user.id,
                title="Toggled user status", note=f"Username: {user.username} | Active: {user.is_active}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': 'User status updated', 'is_active': user.is_active})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/user/<int:user_id>', methods=['DELETE'])
@login_required
@super_admin_required
def delete_user(user_id):
    if user_id == current_user.id:
        return jsonify({'success': False, 'message': 'Cannot delete yourself'}), 403
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    uname = user.username
    uid = user.id
    try:
        db.session.delete(user)
        db.session.commit()
        try:
            log_activity(action="delete_user", entity_type="user", entity_id=uid,
                title="Deleted user", note=f"Username: {uname}", payment_method="system")
        except Exception as e:
            print("❌ Activity log error:", e)
        return jsonify({'success': True, 'message': 'User deleted successfully'})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/settings', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def api_settings_alias():
    settings = Settings.query.first()
    if not settings:
        settings = Settings()
        db.session.add(settings)
        db.session.commit()
    try:
        data = request.get_json(silent=True) or {}
        _apply_settings(settings, data)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Saved'}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': str(e)}), 500


@admin_bp.route('/api/pending-count', methods=['GET'])
@login_required
def admin_pending_count_api():
    count = Booking.query.filter(Booking.status == 'pending').count()
    return jsonify({'pending': count}), 200


# ========================================
# NOTIFICATIONS
# ========================================

@admin_bp.route('/api/notifications', methods=['GET'])
@login_required
def api_notifications():
    items = Notification.query.filter(
        (Notification.user_id == None) | (Notification.user_id == current_user.id)
    ).order_by(Notification.created_at.desc()).limit(20).all()
    return jsonify({"success": True, "items": [
        {"id": n.id, "title": n.title, "message": n.message, "url": n.url,
         "type": n.type, "is_read": n.is_read,
         "created_at": n.created_at.isoformat() if n.created_at else None}
        for n in items]})


@admin_bp.route('/api/notifications/unread-count', methods=['GET'])
@login_required
def api_notifications_unread_count():
    count = Notification.query.filter(
        ((Notification.user_id == None) | (Notification.user_id == current_user.id)),
        Notification.is_read == False
    ).count()
    return jsonify({"success": True, "count": count})


@admin_bp.route('/api/notifications/<int:notif_id>/read', methods=['POST'])
@login_required
def api_notifications_mark_read(notif_id):
    n = Notification.query.get_or_404(notif_id)
    if n.user_id is not None and n.user_id != current_user.id:
        return jsonify({"success": False, "message": "Unauthorized"}), 403
    n.is_read = True
    db.session.commit()
    return jsonify({"success": True})


# =====================================================================
# INVOICES — الفواتير (عرض + إرجاع + استبدال)
# =====================================================================

def _invoice_period_range(period, date_from='', date_to=''):
    """يرجع (start_datetime, end_datetime) حسب الفترة المختارة."""
    today = datetime.now().date()

    if period == 'today':
        start, end = today, today
    elif period == 'yesterday':
        y = today - timedelta(days=1)
        start, end = y, y
    elif period == 'week':
        start, end = today - timedelta(days=7), today
    elif period == 'month':
        start, end = today.replace(day=1), today
    elif period == 'custom':
        try:
            start = datetime.strptime(date_from, '%Y-%m-%d').date() if date_from else today
            end = datetime.strptime(date_to, '%Y-%m-%d').date() if date_to else today
        except (ValueError, TypeError):
            start, end = today, today
        if start > end:
            start, end = end, start
    else:  # all
        return None, None

    return (datetime.combine(start, datetime.min.time()),
            datetime.combine(end, datetime.max.time()))


@admin_bp.route('/invoices')
@login_required
@permission_required('can_view_reports')
def invoices():
    from app.models.pos_session import POSSession

    period       = request.args.get('period', 'today')
    session_type = request.args.get('session_type', 'all')
    payment      = request.args.get('payment', 'all')
    returned     = request.args.get('returned', 'all')   # all | yes | no
    search       = (request.args.get('search') or '').strip()
    date_from    = request.args.get('date_from', '')
    date_to      = request.args.get('date_to', '')

    start_date, end_date = _invoice_period_range(period, date_from, date_to)

    query = POSSession.query.filter(POSSession.status == 'paid')
    if start_date:
        query = query.filter(POSSession.created_at >= start_date)
    if end_date:
        query = query.filter(POSSession.created_at <= end_date)
    if session_type != 'all':
        query = query.filter(POSSession.session_type == session_type)
    if payment != 'all':
        query = query.filter(POSSession.payment_method == payment)
    if search:
        like = f'%{search}%'
        conditions = [
            POSSession.customer_name.ilike(like),
            POSSession.customer_phone.ilike(like),
        ]
        # البحث برقم الفاتورة أيضاً (#00012 أو 12)
        digits = search.lstrip('#').lstrip('0')
        if digits.isdigit():
            conditions.append(POSSession.id == int(digits))
        query = query.filter(db.or_(*conditions))

    sessions = query.order_by(POSSession.created_at.desc()).all()

    if returned == 'yes':
        sessions = [s for s in sessions if s.has_returns]
    elif returned == 'no':
        sessions = [s for s in sessions if not s.has_returns]

    gross_total    = sum(s.total_amount or 0 for s in sessions)
    refunded_total = sum(s.get_refunded_total() for s in sessions)
    exchange_total = sum(s.get_exchange_total() for s in sessions)
    net_total      = sum(s.get_net_total() for s in sessions)
    returned_count = sum(1 for s in sessions if s.has_returns)

    return render_template('admin/invoices.html',
        sessions=sessions, count=len(sessions),
        gross_total=gross_total, refunded_total=refunded_total,
        exchange_total=exchange_total, net_total=net_total,
        returned_count=returned_count,
        period=period, session_type=session_type, payment=payment,
        returned=returned, search=search,
        date_from=date_from, date_to=date_to,
    )


@admin_bp.route('/invoices/<int:session_id>')
@login_required
@permission_required('can_view_reports')
def invoice_detail(session_id):
    from app.models.pos_session import POSSession

    session_obj = POSSession.query.get_or_404(session_id)

    products = (Product.query
                .filter_by(is_active=True, show_in_pos=True)
                .order_by(Product.name_ku.asc())
                .all())

    return render_template('admin/invoice_detail.html',
        session=session_obj,
        lines=session_obj.get_return_lines(),
        returns=session_obj.get_returns(),
        products=products,
        back_args=request.args.to_dict(),
    )


@admin_bp.route('/invoices/<int:session_id>/return', methods=['POST'])
@login_required
@permission_required('can_view_reports')
def invoice_return(session_id):
    from app.models.pos_session import POSSession
    from app.services.return_service import process_invoice_return, ReturnError

    session_obj = POSSession.query.get_or_404(session_id)

    mode          = (request.form.get('mode') or 'partial').strip()
    # checkbox: موجود => True، غير موجود (غير مؤشّر) => False
    restock       = to_bool(request.form.get('restock'), default=False)
    return_play   = to_bool(request.form.get('return_play_time'), default=False)
    reason        = (request.form.get('reason') or '').strip() or None
    refund_method = (request.form.get('refund_method') or '').strip() or None

    # أسطر الإرجاع: qty_<order_item_id>
    return_items = []
    for key, value in request.form.items():
        if not key.startswith('qty_'):
            continue
        try:
            item_id = int(key[4:])
            qty = int(value or 0)
        except (TypeError, ValueError):
            continue
        if qty > 0:
            return_items.append({'order_item_id': item_id, 'quantity': qty})

    # منتجات الاستبدال: exchange_items = JSON
    exchange_items = []
    raw_exchange = (request.form.get('exchange_items') or '').strip()
    if raw_exchange:
        try:
            parsed = json.loads(raw_exchange)
            if isinstance(parsed, list):
                exchange_items = parsed
        except (ValueError, TypeError):
            flash(_tr('صيغة منتجات الاستبدال غير صحيحة!'), 'danger')
            return redirect(url_for('admin.invoice_detail', session_id=session_id))

    try:
        pos_return, warnings = process_invoice_return(
            session_obj,
            return_items=return_items,
            exchange_items=exchange_items,
            mode=mode,
            restock=restock,
            reason=reason,
            refund_method=refund_method,
            user_id=getattr(current_user, 'id', None),
            return_play_time=return_play,
        )
    except ReturnError as e:
        db.session.rollback()
        flash(str(e), 'danger')
        return redirect(url_for('admin.invoice_detail', session_id=session_id))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ في تنفيذ الإرجاع: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.invoice_detail', session_id=session_id))

    for msg in warnings:
        flash(msg, 'warning')

    balance = int(round(pos_return.balance or 0))
    if balance > 0:
        flash(_tr('تم تنفيذ الإرجاع ✅ | يُعاد للزبون: {p0:,} IQD', p0=balance), 'success')
    elif balance < 0:
        flash(_tr('تم تنفيذ الاستبدال ✅ | على الزبون دفع: {p0:,} IQD', p0=abs(balance)), 'success')
    else:
        flash(_tr('تم تنفيذ الاستبدال ✅ | لا يوجد فرق مالي'), 'success')

    log_activity(
        action='pos_return',
        entity_type='pos_session',
        entity_id=session_obj.id,
        title=f'إرجاع/استبدال على الفاتورة #{session_obj.id}',
        note=(f'نوع: {pos_return.return_type} | '
              f'مرجع: {int(round(pos_return.refund_amount or 0)):,} | '
              f'استبدال: {int(round(pos_return.exchange_amount or 0)):,} | '
              f'الصافي الجديد: {int(round(session_obj.get_net_total())):,}'),
        amount=-balance if balance > 0 else abs(balance),
        payment_method=pos_return.refund_method,
    )

    # ✅ إعادة طباعة الفاتورة المحدّثة مباشرة
    return redirect(url_for('pos.receipt', session_id=session_obj.id,
                            autoprint=1, back='invoices'))


@admin_bp.route('/invoices/return/<int:return_id>/undo', methods=['POST'])
@login_required
@super_admin_required
def invoice_return_undo(return_id):
    from app.models.pos_return import POSReturn
    from app.services.return_service import revert_invoice_return, ReturnError

    pos_return = POSReturn.query.get_or_404(return_id)
    session_id = pos_return.session_id

    try:
        revert_invoice_return(pos_return)
        flash(_tr('تم التراجع عن عملية الإرجاع ✅'), 'success')
        log_activity(
            action='pos_return_undo',
            entity_type='pos_session',
            entity_id=session_id,
            title=f'تراجع عن إرجاع الفاتورة #{session_id}',
        )
    except ReturnError as e:
        db.session.rollback()
        flash(str(e), 'danger')
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ في التراجع: {p0}', p0=str(e)), 'danger')

    return redirect(url_for('admin.invoice_detail', session_id=session_id))



# ========================================
# REPORTS
# ========================================

@admin_bp.route('/reports')
@login_required
@permission_required('can_view_reports')
def reports():
    from_date_str = request.args.get('from')
    to_date_str = request.args.get('to')
    try:
        from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date() if from_date_str else date.today()
        to_date = datetime.strptime(to_date_str, '%Y-%m-%d').date() if to_date_str else date.today()
    except (ValueError, TypeError):
        from_date = date.today()
        to_date = date.today()
    if from_date > to_date:
        from_date, to_date = to_date, from_date
    start_datetime = datetime.combine(from_date, datetime.min.time())
    end_datetime = datetime.combine(to_date, datetime.max.time())
    bookings = Booking.query.filter(Booking.date >= from_date, Booking.date <= to_date, Booking.status.in_(['confirmed', 'completed'])).all()
    total_bookings = len(bookings)
    booking_revenue = sum(b.final_price or 0 for b in bookings)
    orders = Order.query.filter(Order.created_at >= start_datetime, Order.created_at <= end_datetime, Order.status.in_(['confirmed', 'completed', 'delivered'])).all()
    total_orders = len(orders)
    order_revenue = sum(o.total_price or 0 for o in orders)
    pos_revenue = pos_cash = pos_card = pos_credit = total_pos_sessions = active_pos_sessions = 0
    pos_gross_revenue = pos_refunded = pos_exchanged = pos_returns_count = 0
    if POSSession:
        pos_sessions = POSSession.query.filter(POSSession.created_at >= start_datetime, POSSession.created_at <= end_datetime, POSSession.status == 'paid').all()
        total_pos_sessions = len(pos_sessions)
        # ✅ الإيراد = الصافي بعد الإرجاع والاستبدال (get_net_total)
        pos_revenue = sum(s.get_net_total() for s in pos_sessions)
        # split bills count each part under its own method
        pos_cash = sum(s.payment_breakdown().get('cash', 0) for s in pos_sessions)
        pos_card = sum(s.payment_breakdown().get('card', 0) for s in pos_sessions)
        pos_credit = sum(s.payment_breakdown().get('credit', 0) for s in pos_sessions)
        pos_gross_revenue = sum(s.total_amount or 0 for s in pos_sessions)
        pos_refunded = sum(s.get_refunded_total() for s in pos_sessions)
        pos_exchanged = sum(s.get_exchange_total() for s in pos_sessions)
        pos_returns_count = sum(len(s.get_returns()) for s in pos_sessions)
        active_pos_sessions = POSSession.query.filter_by(status='active').count()
    # Coach lessons: counted when paid (the price includes the court).
    from app.models.coach_lesson import CoachLesson
    paid_lessons = CoachLesson.query.filter(CoachLesson.paid_at >= start_datetime, CoachLesson.paid_at <= end_datetime,
                                            CoachLesson.paid_amount > 0).all()
    lesson_count = len(paid_lessons)
    lesson_revenue = sum(x.paid_amount or 0 for x in paid_lessons)
    lesson_cash = sum(x.paid_amount or 0 for x in paid_lessons if x.paid_method != 'card')
    lesson_card = lesson_revenue - lesson_cash
    total_revenue = booking_revenue + order_revenue + pos_revenue + lesson_revenue
    # Membership cards: money received for card sales, renewals and top-ups. Not added to
    # revenue (that is counted when the credit is spent on a bill or booking); shown so the
    # cash drawer adds up.
    from app.models.membership import CardTransaction
    card_rows = CardTransaction.query.filter(CardTransaction.created_at >= start_datetime,
                                             CardTransaction.created_at <= end_datetime,
                                             CardTransaction.money_in > 0).all()
    card_money_cash = sum(t.money_in or 0 for t in card_rows if t.method == 'cash')
    card_money_card = sum(t.money_in or 0 for t in card_rows if t.method == 'card')
    manual_debts = ManualDebt.query.filter(ManualDebt.date >= from_date, ManualDebt.date <= to_date).order_by(ManualDebt.date.desc(), ManualDebt.id.desc()).all()
    manual_debt_count = len(manual_debts)
    manual_debt_total = sum((d.amount or 0) for d in manual_debts)
    manual_debt_paid_total = sum((d.paid_amount or 0) for d in manual_debts)
    manual_debt_remaining_total = sum(max(0, (d.amount or 0) - (d.paid_amount or 0)) for d in manual_debts)
    expenses = Expense.query.filter(Expense.date >= from_date, Expense.date <= to_date).order_by(Expense.date.desc(), Expense.id.desc()).all()
    expense_count = len(expenses)
    total_expenses = sum((e.amount or 0) for e in expenses)
    expense_by_category = {}
    for exp in expenses:
        cat = exp.get_category_name()
        if cat not in expense_by_category: expense_by_category[cat] = 0
        expense_by_category[cat] += exp.amount
    expense_cash = sum((e.amount or 0) for e in expenses if e.payment_method == 'cash')
    expense_card = sum((e.amount or 0) for e in expenses if e.payment_method == 'card')
    net_profit = total_revenue - total_expenses
    today_start = datetime.combine(date.today(), datetime.min.time())
    today_end = datetime.combine(date.today(), datetime.max.time())
    activities = ActivityLog.query.filter(ActivityLog.created_at >= today_start, ActivityLog.created_at <= today_end).order_by(ActivityLog.created_at.desc()).limit(50).all()
    return render_template('admin/reports.html',
        from_date=from_date.strftime('%Y-%m-%d'), to_date=to_date.strftime('%Y-%m-%d'),
        total_bookings=total_bookings, booking_revenue=booking_revenue,
        total_orders=total_orders, order_revenue=order_revenue,
        total_pos_sessions=total_pos_sessions, active_pos_sessions=active_pos_sessions,
        pos_revenue=pos_revenue, pos_cash=pos_cash, pos_card=pos_card, pos_credit=pos_credit,
        card_money_cash=card_money_cash, card_money_card=card_money_card,
        lesson_count=lesson_count, lesson_revenue=lesson_revenue, lesson_cash=lesson_cash, lesson_card=lesson_card,
        report_month=(date.today().replace(day=1) - timedelta(days=1)).strftime('%Y-%m'),
        report_month_max=date.today().strftime('%Y-%m'),
        pos_gross_revenue=pos_gross_revenue, pos_refunded=pos_refunded,
        pos_exchanged=pos_exchanged, pos_returns_count=pos_returns_count,
        total_revenue=total_revenue, activities=activities,
        manual_debts=manual_debts, manual_debt_count=manual_debt_count,
        manual_debt_total=manual_debt_total, manual_debt_paid_total=manual_debt_paid_total,
        manual_debt_remaining_total=manual_debt_remaining_total,
        expenses=expenses, expense_count=expense_count, total_expenses=total_expenses,
        expense_by_category=expense_by_category, expense_cash=expense_cash,
        expense_card=expense_card, net_profit=net_profit)


# ========================================
# MANUAL DEBTS
# ========================================

@admin_bp.route("/manual-debts/add", methods=["POST"])
@login_required
@permission_required('can_view_reports')
def add_manual_debt():
    try:
        name = (request.form.get("name") or "").strip()
        phone = (request.form.get("phone") or "").strip() or None
        note = (request.form.get("note") or "").strip() or None
        try: amount = int(request.form.get("amount") or 0)
        except (ValueError, TypeError): amount = 0
        if not name:
            flash(_tr("الاسم مطلوب"), "danger")
            return redirect(url_for("admin.reports"))
        if amount <= 0:
            flash(_tr("المبلغ يجب أن يكون أكبر من صفر"), "danger")
            return redirect(url_for("admin.reports"))
        date_str = request.form.get("date")
        try: debt_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except (ValueError, TypeError): debt_date = date.today()
        from_date = request.form.get("from")
        to_date = request.form.get("to")
        d = ManualDebt(name=name, phone=phone, amount=amount, paid_amount=0, note=note, date=debt_date, status="open")
        db.session.add(d)
        db.session.commit()
        flash(_tr("تمت إضافة الدين بنجاح ✅"), "success")
        return redirect(url_for("admin.reports", **{'from': from_date, 'to': to_date} if from_date and to_date else {}))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), "danger")
        return redirect(url_for("admin.reports"))


@admin_bp.route("/manual-debts/<int:debt_id>/mark-paid", methods=["POST"])
@login_required
@permission_required('can_view_reports')
def mark_manual_debt_paid_route(debt_id):
    try:
        from_date = request.args.get("from")
        to_date = request.args.get("to")
        d = ManualDebt.query.get_or_404(debt_id)
        d.paid_amount = int(d.amount or 0)
        d.status = "paid"
        db.session.commit()
        flash(_tr("تم تسديد الدين ✅"), "success")
        return redirect(url_for("admin.reports", **{'from': from_date, 'to': to_date} if from_date and to_date else {}))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), "danger")
        return redirect(url_for("admin.reports"))


# ========================================
# EXPENSES
# ========================================

from app.models.expense import Expense


@admin_bp.route('/expenses')
@login_required
@permission_required('can_view_reports')
def manage_expenses():
    from_date_str = request.args.get('from')
    to_date_str = request.args.get('to')
    category_filter = request.args.get('category', 'all')
    try:
        from_date = datetime.strptime(from_date_str, '%Y-%m-%d').date() if from_date_str else date.today()
        to_date = datetime.strptime(to_date_str, '%Y-%m-%d').date() if to_date_str else date.today()
    except (ValueError, TypeError):
        from_date = date.today()
        to_date = date.today()
    if from_date > to_date:
        from_date, to_date = to_date, from_date
    query = Expense.query.filter(Expense.date >= from_date, Expense.date <= to_date)
    if category_filter != 'all':
        query = query.filter_by(category=category_filter)
    expenses = query.order_by(Expense.date.desc(), Expense.id.desc()).all()
    category_totals = {}
    total_amount = 0
    for exp in expenses:
        cat = exp.category
        if cat not in category_totals: category_totals[cat] = 0
        category_totals[cat] += exp.amount
        total_amount += exp.amount
    categories = Expense.get_categories()
    return render_template('admin/expenses.html', expenses=expenses, categories=categories,
        category_totals=category_totals, total_amount=total_amount,
        from_date=from_date.strftime('%Y-%m-%d'), to_date=to_date.strftime('%Y-%m-%d'),
        current_category=category_filter)


@admin_bp.route('/expenses/add', methods=['POST'])
@login_required
@permission_required('can_view_reports')
def add_expense():
    try:
        date_str = request.form.get('date')
        category = (request.form.get('category') or '').strip()
        amount_str = request.form.get('amount', '0')
        description = (request.form.get('description') or '').strip()
        payment_method = request.form.get('payment_method', 'cash')
        if not category:
            flash(_tr('الرجاء اختيار فئة المصروف'), 'danger')
            return redirect(url_for('admin.reports'))
        try: amount = int(amount_str)
        except (ValueError, TypeError): amount = 0
        if amount <= 0:
            flash(_tr('المبلغ يجب أن يكون أكبر من صفر'), 'danger')
            return redirect(url_for('admin.reports'))
        try: expense_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError): expense_date = date.today()
        expense = Expense(date=expense_date, category=category, amount=amount,
            description=description, payment_method=payment_method, created_by=current_user.id)
        db.session.add(expense)
        db.session.commit()
        try:
            log_activity(action="add_expense", entity_type="expense", entity_id=expense.id,
                title="Added expense", note=f"{expense.get_category_name()} | {description or '-'}",
                amount=amount, payment_method="expense")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تمت إضافة المصروف بنجاح ✅ | المبلغ: {p0:,} IQD', p0=amount), 'success')
        from_date = request.form.get('from')
        to_date = request.form.get('to')
        return redirect(url_for('admin.reports', **({'from': from_date, 'to': to_date} if from_date and to_date else {})))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.reports'))


# =====================================================================
# ✅ FIX 3: admin_live_dashboard — أضف cancel_requests للـ JS badge
# =====================================================================
@admin_bp.route('/api/live-dashboard', methods=['GET'])
@login_required
def admin_live_dashboard():
    total_bookings = Booking.query.count()

    # ✅ pending فقط للـ badge الأصفر
    pending_bookings_count = Booking.query.filter(
        Booking.status == 'pending'
    ).count()

    # ✅ cancel requests منفصل للـ badge الأحمر
    cancel_requests_count = Booking.query.filter_by(status='pending_cancel').count()

    pending_orders_count = Order.query.filter_by(status='pending').count()
    new_training_requests_count = CoachTrainingRequest.query.filter_by(status='new').count()
    unread_notifications_count = Notification.query.filter(
        ((Notification.user_id == None) | (Notification.user_id == current_user.id)),
        Notification.is_read == False
    ).count()
    today_bookings = Booking.query.filter(Booking.date == date.today()).count()
    today_revenue = db.session.query(db.func.sum(Booking.final_price)).filter(
        Booking.status.in_(['confirmed', 'completed']), Booking.date == date.today()).scalar() or 0
    total_orders = Order.query.count()
    store_revenue = db.session.query(db.func.sum(Order.total_price)).filter(
        Order.status.in_(['confirmed', 'completed', 'delivered'])).scalar() or 0
    total_products = Product.query.filter_by(is_active=True).count()

    return jsonify({'success': True,
        'counts': {
            'pending_bookings': pending_bookings_count,
            'cancel_requests': cancel_requests_count,      # ✅ جديد
            'pending_orders': pending_orders_count,
            'new_training_requests': new_training_requests_count,
            'pending_lessons': _pending_lessons(),
            'unread_notifications': unread_notifications_count
        },
        'stats': {
            'total_bookings': total_bookings,
            'today_bookings': today_bookings,
            'today_revenue': float(today_revenue or 0),
            'total_orders': total_orders,
            'store_revenue': float(store_revenue or 0),
            'total_products': total_products
        }
    })


@admin_bp.route('/dashboard/live-data')
@login_required
def dashboard_live_data():
    if current_user.role != 'super_admin':
        if not getattr(current_user, 'can_access_dashboard', False):
            return jsonify({'success': False, 'message': 'Unauthorized'}), 403
    today = date.today()
    start_of_day = datetime.combine(today, time.min)
    end_of_day = datetime.combine(today, time.max)
    today_bookings = Booking.query.filter(Booking.date == today).count()
    pending_bookings = Booking.query.filter(Booking.status.in_(['pending', 'pending_cancel'])).count()
    today_orders = Order.query.filter(Order.created_at >= start_of_day, Order.created_at <= end_of_day).count()
    today_revenue = db.session.query(func.coalesce(func.sum(Booking.final_price), 0)).filter(
        Booking.status.in_(['confirmed', 'completed']), Booking.date == today).scalar() or 0
    recent_bookings = Booking.query.order_by(Booking.created_at.desc()).limit(8).all()
    recent_orders = Order.query.order_by(Order.created_at.desc()).limit(8).all()
    start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    today_logs = ActivityLog.query.filter(ActivityLog.created_at >= start, ActivityLog.created_at < end).order_by(ActivityLog.created_at.desc()).limit(20).all()
    return jsonify({'success': True, 'today_bookings': today_bookings, 'pending_bookings': pending_bookings,
        'today_orders': today_orders, 'today_revenue': float(today_revenue or 0),
        'recent_bookings': [{'id': b.id, 'customer_name': b.customer_name,
            'stadium_name': b.stadium.name if getattr(b, 'stadium', None) else '-',
            'date': str(b.date) if b.date else '-', 'status': b.status or 'pending'} for b in recent_bookings],
        'recent_orders': [{'id': o.id, 'customer_name': o.customer_name,
            'total_price': float(o.total_price or 0), 'status': o.status or 'pending'} for o in recent_orders],
        'today_logs': [{'id': log.id, 'time': format_clock(log.created_at) if log.created_at else '-',
            'title': log.title, 'note': log.note, 'action': log.action,
            'entity_type': log.entity_type, 'entity_id': log.entity_id,
            'payment_method': log.payment_method,
            'username': log.user.username if getattr(log, 'user', None) else '-',
            'amount': float(log.amount) if log.amount is not None else None} for log in today_logs]
    }), 200


@admin_bp.route('/expenses/<int:expense_id>/edit', methods=['POST'])
@login_required
@permission_required('can_view_reports')
def edit_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    try:
        date_str = request.form.get('date')
        category = (request.form.get('category') or '').strip()
        amount_str = request.form.get('amount', '0')
        description = (request.form.get('description') or '').strip()
        payment_method = request.form.get('payment_method', 'cash')
        reference_number = (request.form.get('reference_number') or '').strip() or None
        if not category:
            flash(_tr('الرجاء اختيار فئة المصروف'), 'danger')
            return redirect(url_for('admin.manage_expenses'))
        try: amount = int(amount_str)
        except (ValueError, TypeError): amount = 0
        if amount <= 0:
            flash(_tr('المبلغ يجب أن يكون أكبر من صفر'), 'danger')
            return redirect(url_for('admin.manage_expenses'))
        try: expense_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError): expense_date = expense.date
        expense.date = expense_date
        expense.category = category
        expense.amount = amount
        expense.description = description
        expense.payment_method = payment_method
        expense.reference_number = reference_number
        expense.updated_at = datetime.utcnow()
        db.session.commit()
        try:
            log_activity(action="edit_expense", entity_type="expense", entity_id=expense.id,
                title="Updated expense", note=f"{expense.get_category_name()} | {description or '-'}",
                amount=amount, payment_method="expense")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تم تحديث المصروف بنجاح ✅'), 'success')
        from_date = request.form.get('from')
        to_date = request.form.get('to')
        category_filter = request.form.get('category_filter', 'all')
        return redirect(url_for('admin.manage_expenses',
            **({'from': from_date, 'to': to_date, 'category': category_filter} if from_date and to_date else {})))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_expenses'))


@admin_bp.route('/expenses/<int:expense_id>/delete', methods=['POST'])
@login_required
@permission_required('can_view_reports')
def delete_expense(expense_id):
    expense = Expense.query.get_or_404(expense_id)
    try:
        eid = expense.id
        eamount = expense.amount
        ecat = expense.get_category_name()
        db.session.delete(expense)
        db.session.commit()
        try:
            log_activity(action="delete_expense", entity_type="expense", entity_id=eid,
                title="Deleted expense", note=f"{ecat} | Amount: {eamount:,} IQD",
                amount=eamount, payment_method="expense")
        except Exception as e:
            print("❌ Activity log error:", e)
        flash(_tr('تم حذف المصروف بنجاح ✅'), 'success')
        from_date = request.args.get('from')
        to_date = request.args.get('to')
        category_filter = request.args.get('category', 'all')
        return redirect(url_for('admin.manage_expenses',
            **({'from': from_date, 'to': to_date, 'category': category_filter} if from_date and to_date else {})))
    except Exception as e:
        db.session.rollback()
        flash(_tr('خطأ: {p0}', p0=str(e)), 'danger')
        return redirect(url_for('admin.manage_expenses'))



# ========================================
# ✅ CANCEL REQUESTS — قبول أو رفض طلب الإلغاء
# ========================================

@admin_bp.route('/api/booking/<int:booking_id>/approve-cancel', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def approve_cancel_request(booking_id):
    """الأدمن يوافق على الإلغاء — يلغي الحجز ويُرسل لـ Tapane"""
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404
    if booking.status != 'pending_cancel':
        return jsonify({'success': False, 'message': _tr('هذا الحجز ليس في حالة طلب إلغاء')}), 400

    booking.status = 'cancelled'
    booking.confirmed_at = None
    if hasattr(booking, 'confirmed_by'):
        booking.confirmed_by = None

    existing_notes = booking.notes or ''
    extra_note = '[Cancel approved by admin]'
    if extra_note not in existing_notes:
        booking.notes = f"{existing_notes}\n{extra_note}".strip()

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': _tr('خطأ: {p0}', p0=str(e))}), 500

    # ✅ أرسل إلى Tapane أن الإلغاء تم
    tapane_synced, tapane_error = _sync_booking_after_admin_status_change(booking, 'cancelled')

    try:
        notify_admins(
            title="Cancel request approved ✅",
            message=f"Booking #{booking.id} cancelled for {booking.customer_name}",
            url=f"/admin/booking/{booking.id}",
            ntype="booking_cancelled"
        )
    except Exception as e:
        print("❌ Notification error:", e)

    try:
        log_activity(
            action="approve_cancel_request", entity_type="booking", entity_id=booking.id,
            title="Approved cancel request",
            note=f"Customer: {booking.customer_name} | Source: {booking.source}",
            amount=int(booking.final_price or 0), payment_method="booking"
        )
    except Exception as e:
        print("❌ Activity log error:", e)

    return jsonify({
        'success': True,
        'message': _tr('تم قبول طلب الإلغاء وإلغاء الحجز ✅'),
        'booking_id': booking.id,
        'new_status': 'cancelled',
        'tapane_synced': tapane_synced,
        'tapane_error': tapane_error
    })


@admin_bp.route('/api/booking/<int:booking_id>/reject-cancel', methods=['POST'])
@login_required
@permission_required('can_manage_bookings')
def reject_cancel_request(booking_id):
    """الأدمن يرفض طلب الإلغاء — يرجع الحجز لـ confirmed"""
    booking = Booking.query.get(booking_id)
    if not booking:
        return jsonify({'success': False, 'message': 'Booking not found'}), 404
    if booking.status != 'pending_cancel':
        return jsonify({'success': False, 'message': _tr('هذا الحجز ليس في حالة طلب إلغاء')}), 400

    booking.status = 'confirmed'

    existing_notes = booking.notes or ''
    extra_note = '[Cancel request rejected by admin — booking remains confirmed]'
    if extra_note not in existing_notes:
        booking.notes = f"{existing_notes}\n{extra_note}".strip()

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'message': _tr('خطأ: {p0}', p0=str(e))}), 500

    # ✅ أخبر Tapane أن الحجز لا يزال confirmed
    tapane_synced, tapane_error = _sync_booking_after_admin_status_change(booking, 'confirmed')

    try:
        log_activity(
            action="reject_cancel_request", entity_type="booking", entity_id=booking.id,
            title="Rejected cancel request",
            note=f"Customer: {booking.customer_name} | Booking remains confirmed",
            amount=int(booking.final_price or 0), payment_method="booking"
        )
    except Exception as e:
        print("❌ Activity log error:", e)

    return jsonify({
        'success': True,
        'message': _tr('تم رفض طلب الإلغاء — الحجز لا يزال مؤكداً ✅'),
        'booking_id': booking.id,
        'new_status': 'confirmed',
        'tapane_synced': tapane_synced,
        'tapane_error': tapane_error
    })


# Venue operations pages (closures, waitlist, recurring bookings, tournaments, stock).
from app.routes import admin_ops  # noqa: E402,F401
from app.routes import admin_members  # noqa: E402,F401
from app.routes import admin_lessons  # noqa: E402,F401
from app.routes import admin_report  # noqa: E402,F401
from app.routes import admin_owner  # noqa: E402,F401
from app.routes import admin_site  # noqa: E402,F401
