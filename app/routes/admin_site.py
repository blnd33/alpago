"""Admin: photos for the public website (Settings > Website photos)."""
from flask import current_app, flash, redirect, request, url_for
from flask_login import login_required

from app.routes.admin import admin_bp
from app.utils.permissions import permission_required
from app.utils import site_photos


@admin_bp.route('/settings/site-photo/<slot>', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def site_photo_save(slot):
    back = url_for('admin.manage_settings') + '#site-photos'
    if slot not in site_photos.SLOTS:
        flash('Unknown photo.', 'danger')
        return redirect(back)
    if request.form.get('remove'):
        site_photos.delete_photo(current_app.static_folder, slot)
        flash('Photo removed. The website shows its illustration again.', 'success')
        return redirect(back)
    file = request.files.get('photo')
    if not file or not file.filename:
        flash('Choose a photo first.', 'warning')
        return redirect(back)
    try:
        site_photos.save_photo(current_app.static_folder, slot, file)
    except ValueError as exc:
        flash(str(exc), 'danger')
        return redirect(back)
    flash('Photo saved. It is live on the website.', 'success')
    return redirect(back)
