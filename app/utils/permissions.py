"""Role / permission decorators shared by the admin panel and the POS."""
from functools import wraps

from flask import redirect, url_for, flash, request, jsonify
from flask_login import current_user


def _wants_json():
    return (request.is_json
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or '/api/' in request.path
            or request.method in ('PUT', 'DELETE'))


def _deny(message='You do not have permission for this action.'):
    if _wants_json():
        return jsonify({'success': False, 'message': message}), 403
    flash(message, 'danger')
    # Avoid redirect loops: send the user to the first page they *can* open.
    return redirect(url_for('admin.admin_home'))


def super_admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            return redirect(url_for('auth.login', next=request.path))
        if not current_user.is_super_admin:
            return _deny('Only the super admin can do this.')
        return f(*args, **kwargs)
    return wrapper


def permission_required(permission_attr: str):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                return redirect(url_for('auth.login', next=request.path))
            if not current_user.has_perm(permission_attr):
                return _deny()
            return f(*args, **kwargs)
        return wrapper
    return decorator


def first_allowed_endpoint(user):
    """Where to send a user after login (first page they can access)."""
    order = [
        ('can_access_dashboard', 'admin.dashboard'),
        ('can_manage_bookings', 'admin.manage_bookings'),
        ('can_use_pos', 'pos.index'),
        ('can_manage_products', 'admin.manage_products'),
        ('can_manage_orders', 'admin.manage_orders'),
        ('can_manage_stadiums', 'admin.manage_stadiums'),
        ('can_view_reports', 'admin.reports'),
        ('can_manage_settings', 'admin.manage_settings'),
        ('can_manage_members', 'admin.members'),
    ]
    if user.is_super_admin:
        return 'admin.dashboard'
    for attr, endpoint in order:
        if getattr(user, attr, False):
            return endpoint
    return None
