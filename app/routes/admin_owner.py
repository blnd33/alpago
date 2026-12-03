"""Owner's live dashboard, made for the phone (/admin/owner), and its JSON feed."""
from flask import render_template, jsonify, session
from flask_login import login_required

from app.routes.admin import admin_bp
from app.services import owner_live
from app.utils.permissions import permission_required


@admin_bp.route('/owner')
@login_required
@permission_required('can_view_reports')
def owner_dashboard():
    return render_template('admin/owner.html', data=owner_live.snapshot(lang=session.get('lang', 'en')))


@admin_bp.route('/owner/api/live')
@login_required
@permission_required('can_view_reports')
def owner_live_api():
    resp = jsonify({'success': True, **owner_live.snapshot(lang=session.get('lang', 'en'))})
    resp.headers['Cache-Control'] = 'no-store'
    return resp
