"""Admin > Backups (super admin only): see the automatic backups, make one now, download or email one.

The files hold every customer's details and the staff password hashes, so only the super admin sees them."""
from flask import abort, flash, redirect, render_template, send_file, url_for
from flask_login import current_user, login_required

from app.routes.admin import admin_bp
from app.services import backup_service as bk
from app.utils.permissions import super_admin_required


def _log(action, note):
    try:
        from app.services.activity_service import log_activity
        log_activity(action, 'backup', None, title='Backup', note=note)
    except Exception:
        pass


@admin_bp.route('/backups')
@login_required
@super_admin_required
def backups():
    return render_template('admin/backups.html', st=bk.status())


@admin_bp.route('/backups/run', methods=['POST'])
@login_required
@super_admin_required
def backups_run():
    try:
        entry = bk.run('manual', with_files=True)
    except bk.BackupError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('admin.backups'))
    _log('backup_manual', f'{entry["name"]} made by {current_user.username}')
    flash(f'Backup made: {entry["name"]} ({max(1, entry["size"] // 1024)} KB).', 'success')
    return redirect(url_for('admin.backups'))


@admin_bp.route('/backups/email', methods=['POST'])
@login_required
@super_admin_required
def backups_email():
    dbs = [f for f in bk.listing() if f['what'] == 'db']
    if not dbs:
        flash('There is no backup to send yet. Make one first.', 'warning')
        return redirect(url_for('admin.backups'))
    try:
        to = bk.email_copy(dbs[0])
    except bk.BackupError as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('admin.backups'))
    bk._set('bk_last_email', bk._now().strftime('%Y-%m-%d %H:%M'))
    bk._set('bk_last_email_error', '')
    _log('backup_email', f'{dbs[0]["name"]} emailed to {len(to)} address(es) by {current_user.username}')
    flash(f'Sent {dbs[0]["name"]} to {", ".join(to)}.', 'success')
    return redirect(url_for('admin.backups'))


@admin_bp.route('/backups/download/<name>')
@login_required
@super_admin_required
def backups_download(name):
    path = bk.path_of(name)
    if not path:
        abort(404)
    _log('backup_download', f'{name} downloaded by {current_user.username}')
    resp = send_file(path, as_attachment=True, download_name=name, mimetype='application/gzip')
    resp.headers['Cache-Control'] = 'no-store'
    return resp
