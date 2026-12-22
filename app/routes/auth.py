from urllib.parse import urlparse

from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user

from app.models.user import User
from app.utils.permissions import first_allowed_endpoint
from app.utils.rate_limit import rate_limit

auth_bp = Blueprint('auth', __name__)


def _safe_next(target):
    """Only allow relative redirects back into this site."""
    if not target:
        return None
    parts = urlparse(target)
    if parts.scheme or parts.netloc or not target.startswith('/'):
        return None
    return target


def _msg(key):
    """A sign-in message in the visitor's language."""
    from flask import session
    from app.translations import get_translation
    return get_translation(key, session.get('lang', 'en'))


def _home_for(user):
    endpoint = first_allowed_endpoint(user)
    return url_for(endpoint) if endpoint else None


@auth_bp.route('/login', methods=['GET', 'POST'])
@rate_limit(limit=10, per_seconds=60, scope='login')
def login():
    if current_user.is_authenticated:
        home = _home_for(current_user)
        if home:
            return redirect(home)
        logout_user()

    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()
        password = request.form.get('password') or ''
        remember = bool(request.form.get('remember'))

        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            if not user.is_active:
                flash(_msg('lg_disabled'), 'danger')
                return render_template('auth/login.html', username=username), 403

            home = _home_for(user)
            if not home:
                flash(_msg('lg_no_perms'), 'danger')
                return render_template('auth/login.html', username=username), 403

            login_user(user, remember=remember)
            return redirect(_safe_next(request.args.get('next')) or home)

        flash(_msg('lg_bad_login'), 'danger')
        return render_template('auth/login.html', username=username), 401

    return render_template('auth/login.html')


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been signed out.', 'success')
    return redirect(url_for('auth.login'))
