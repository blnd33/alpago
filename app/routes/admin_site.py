"""Admin > Website: everything visitors see on the public website.

Tabs
  texts   every website text in English, Arabic and Kurdish (site_text table)
  look    brand colours, the moving bar at the top, home sections, delivery fee (site_option table)
  photos  the large photos (static/uploads/site)
  sponsors  the sponsors that slide in the moving bar (sponsor table, static/uploads/sponsors)
"""
from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import login_required

from app import db
from app.models.site_content import SiteOption, SiteText, Sponsor
from app.services import gift_service, site_extras
from app.routes.admin import admin_bp
from app.services import site_content
from app.translations_site import SITE_STRINGS
from app.utils import site_photos
from app.utils.permissions import permission_required

LANG_INDEX = {'en': 0, 'ar': 1, 'ku': 2}

PHOTOS = (
    ('hero', 'Home: first screen', 'The big photo behind the club name. Choose your best wide shot.'),
    ('courts', 'Courts', 'Home page, booking tile and beside the court list.'),
    ('academy', 'Academy', 'Coaching, on the home page.'),
    ('tournaments', 'Tournaments', 'Tournaments tile under the first screen.'),
    ('store', 'Store', 'Store tile under the first screen.'),
    ('membership', 'Membership', 'Membership tile under the first screen.'),
    ('lounge', 'Lounge', 'Home page and the lounge on The club page.'),
    ('club', 'The club', 'Top of The club page.'),
    ('visit', 'Visit us', 'Top of the Visit us page and Find us on the home page.'),
)


def _set_opt(key, value):
    row = SiteOption.query.get(key)
    if value in (None, ''):
        if row:
            db.session.delete(row)
        return
    if row is None:
        row = SiteOption(key=key)
        db.session.add(row)
    row.value = value


@admin_bp.route('/website')
@login_required
@permission_required('can_manage_settings')
def website():
    tab = request.args.get('tab', 'texts')
    if tab not in ('texts', 'look', 'photos', 'sponsors', 'extras'):
        tab = 'texts'
    q = (request.args.get('q') or '').strip()
    groups = site_content.GROUPS
    group = request.args.get('group') or (groups[0][0] if groups else '')

    edited = {row.key: row for row in SiteText.query.all()}
    if q:
        needle = q.lower()
        keys = [k for k, vals in SITE_STRINGS.items()
                if needle in k.lower() or any(needle in (v or '').lower() for v in vals)
                or (k in edited and any(needle in (getattr(edited[k], l) or '').lower() for l in LANG_INDEX))]
    else:
        keys = dict(groups).get(group, [])

    counts = {name: sum(1 for k in ks if k in edited) for name, ks in groups}
    return render_template(
        'admin/website.html', tab=tab, q=q, groups=groups, group=group, keys=keys, counts=counts,
        defaults=SITE_STRINGS, edited=edited, placeholders=site_content.placeholders,
        colors=site_content.COLORS, current_colors=site_content.colors(),
        sections=site_content.HOME_SECTIONS, section_on=site_content.section_on,
        bar_on=site_content.bar_on(), delivery_fee=site_content.opt('store_delivery_fee', '5000'),
        photos=PHOTOS, video=site_photos.video_urls(current_app.static_folder),
        video_on=site_content.opt('hero_video', '1') == '1', video_tint=site_content.opt('hero_video_tint', '1') == '1', video_rotate=site_content.opt('hero_video_rotate', '1') == '1',
        sponsor_rows=Sponsor.query.order_by(Sponsor.sort_order, Sponsor.id).all() if tab == 'sponsors' else [],
        video_max=site_photos.VIDEO_MAX_MB, video_start=site_content.video_segment()[0], video_end=site_content.video_segment()[1],
        x_flags=site_extras.FLAGS, x_numbers=site_extras.NUMBERS, x_flag=site_extras.flag, x_number=site_extras.number,
        x_gift_amounts=', '.join(str(v) for v in gift_service.amounts()) if tab == 'extras' else '',
    )


@admin_bp.route('/website/extras', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_extras_save():
    for key, (_label, default) in site_extras.FLAGS.items():
        value = '1' if request.form.get(key) else '0'
        _set_opt(key, None if value == default else value)
    bad = []
    for key, (label, default, lo, hi) in site_extras.NUMBERS.items():
        raw = (request.form.get(key) or '').strip()
        try:
            value = int(raw)
            if not lo <= value <= hi:
                raise ValueError
        except ValueError:
            bad.append(label)
            continue
        _set_opt(key, None if value == default else str(value))
    if 'x_gift_amounts' in request.form:
        raw = request.form.get('x_gift_amounts') or ''
        keep = []
        for part in raw.replace('،', ',').split(','):
            try:
                v = int(float(part.strip().replace(' ', '')))
            except ValueError:
                continue
            if gift_service.MIN_AMOUNT <= v <= gift_service.MAX_AMOUNT and v % 1000 == 0 and v not in keep:
                keep.append(v)
        if keep:
            text = ', '.join(str(v) for v in keep[:6])
            _set_opt('x_gift_amounts', None if text == gift_service.DEFAULT_AMOUNTS else text)
        else:
            bad.append('Gift card amounts')
    db.session.commit()
    site_content.forget()
    if bad:
        flash('Not saved: ' + ', '.join(bad) + '.', 'warning')
    flash('Extras saved. They are live on the website.', 'success')
    return redirect(url_for('admin.website', tab='extras'))



@admin_bp.route('/website/texts', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_texts_save():
    keys = [k for k in request.form.getlist('keys') if k in SITE_STRINGS]
    problems, changed = [], 0
    for key in keys:
        defaults = SITE_STRINGS[key]
        values = {}
        for lang, i in LANG_INDEX.items():
            raw = (request.form.get(f'{key}__{lang}') or '').replace('\r\n', '\n').strip()
            default = (defaults[i] or '').strip()
            if raw == default:
                raw = ''
            # A text with {placeholders} must keep them, or the page would show a gap.
            need = site_content.placeholders(default)
            if raw and need and site_content.placeholders(raw) != need:
                problems.append(f"{key} ({lang.upper()}) must keep {' '.join(sorted(need))}")
                raw = getattr(SiteText.query.get(key), lang, '') or ''
            values[lang] = raw or None

        row = SiteText.query.get(key)
        before = (row.en, row.ar, row.ku) if row else (None, None, None)
        after = (values['en'], values['ar'], values['ku'])
        if before == after:
            continue
        changed += 1
        if not any(after):
            if row:
                db.session.delete(row)
            continue
        if row is None:
            row = SiteText(key=key)
            db.session.add(row)
        row.en, row.ar, row.ku = after

    db.session.commit()
    site_content.forget()
    for p in problems:
        flash(f'Not saved: {p}.', 'warning')
    if changed:
        flash(f'Saved {changed} text{"s" if changed != 1 else ""}. They are live on the website.', 'success')
    elif not problems:
        flash('Nothing changed.', 'info')
    return redirect(url_for('admin.website', tab='texts', group=request.form.get('group') or None,
                            q=request.form.get('q') or None))


@admin_bp.route('/website/texts/reset/<key>', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_text_reset(key):
    row = SiteText.query.get(key)
    if row:
        db.session.delete(row)
        db.session.commit()
        flash('Back to the original text in all three languages.', 'success')
    return redirect(url_for('admin.website', tab='texts', group=request.form.get('group') or None,
                            q=request.form.get('q') or None))


@admin_bp.route('/website/look', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_look_save():
    if request.form.get('reset_colors'):
        for key, *_ in site_content.COLORS:
            _set_opt(key, None)
        db.session.commit()
        flash('Colours are back to terracotta, off-white and black.', 'success')
        return redirect(url_for('admin.website', tab='look'))

    bad = []
    for key, label, default, _help in site_content.COLORS:
        value = (request.form.get(key) or '').strip()
        if value and not value.startswith('#'):
            value = '#' + value
        if not site_content.HEX.match(value):
            bad.append(label)
            continue
        _set_opt(key, None if value.lower() == default.lower() else value.upper())

    _set_opt('bar_on', '1' if request.form.get('bar_on') else '0')
    shown = set(request.form.getlist('sections'))
    hidden = [k for k, _ in site_content.HOME_SECTIONS if k not in shown]
    _set_opt('hidden_sections', ','.join(hidden))

    fee = (request.form.get('store_delivery_fee') or '').strip().replace(',', '')
    if fee:
        if fee.isdigit():
            _set_opt('store_delivery_fee', None if int(fee) == 5000 else str(int(fee)))
        else:
            bad.append('Delivery fee')

    db.session.commit()
    site_content.forget()
    if bad:
        flash('Not saved: ' + ', '.join(bad) + '. Colours look like #B4532F; the fee is a whole number.', 'warning')
    flash('Website look saved. It is live on the website.', 'success')
    return redirect(url_for('admin.website', tab='look'))


@admin_bp.route('/website/video', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_video_save():
    back = url_for('admin.website', tab='photos') + '#home-video'
    static = current_app.static_folder
    if request.form.get('restore'):
        site_photos.delete_uploaded_video(static)
        flash('Back to the built-in video.', 'success')
        return redirect(back)

    _set_opt('hero_video', '1' if request.form.get('show') else '0')
    _set_opt('hero_video_tint', '1' if request.form.get('tint') else '0')
    _set_opt('hero_video_rotate', '1' if request.form.get('rotate') else '0')
    for key, field in (('hero_video_start', 'start'), ('hero_video_end', 'end')):
        raw = (request.form.get(field) or '').strip().replace(',', '.')
        if field in request.form:
            try:
                _set_opt(key, str(max(0.0, float(raw))) if raw else '0')
            except ValueError:
                flash(f'Loop {field} must be a number of seconds, like 7.5.', 'warning')
    saved = []
    for key, label in (('main', 'video'), ('small', 'phone video'), ('poster', 'still')):
        file = request.files.get(key)
        if file and file.filename:
            try:
                site_photos.save_video(static, key, file)
                saved.append(label)
            except ValueError as exc:
                flash(f'{label.capitalize()} not saved: {exc}.', 'danger')
    db.session.commit()
    site_content.forget()
    flash('Home video saved' + (f' (new {", ".join(saved)})' if saved else '') + '. It is live on the website.', 'success')
    return redirect(back)


@admin_bp.route('/settings/site-photo/<slot>', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def site_photo_save(slot):
    back = url_for('admin.website', tab='photos')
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


def _clean_url(raw):
    url = (raw or '').strip()[:300]
    if url and not url.lower().startswith(('http://', 'https://')):
        url = 'https://' + url
    return url or None


@admin_bp.route('/website/sponsors', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_sponsor_save():
    """Add a sponsor, or save one (when the form carries its id)."""
    back = url_for('admin.website', tab='sponsors')
    sponsor_id = request.form.get('id', type=int)
    sponsor = Sponsor.query.get(sponsor_id) if sponsor_id else None
    if sponsor_id and sponsor is None:
        flash('That sponsor no longer exists.', 'warning')
        return redirect(back)

    name = (request.form.get('name') or '').strip()[:120]
    if not name:
        flash('Write the sponsor name.', 'warning')
        return redirect(back)

    is_new = sponsor is None
    if is_new:
        last = db.session.query(db.func.max(Sponsor.sort_order)).scalar() or 0
        sponsor = Sponsor(sort_order=last + 1, is_active=True)
        db.session.add(sponsor)
    sponsor.name = name
    sponsor.url = _clean_url(request.form.get('url'))
    order = request.form.get('sort_order', type=int)
    if order is not None:
        sponsor.sort_order = order
    if not is_new:
        sponsor.is_active = bool(request.form.get('is_active'))
    db.session.flush()  # the new sponsor needs its id for the logo file name

    static = current_app.static_folder
    if request.form.get('remove_logo') and sponsor.logo:
        site_photos.delete_sponsor_logo(static, sponsor.logo)
        sponsor.logo = None
    file = request.files.get('logo')
    if file and file.filename:
        try:
            sponsor.logo = site_photos.save_sponsor_logo(static, sponsor.id, file, sponsor.logo)
        except ValueError as exc:
            db.session.commit()
            flash(f'{name} saved, but the logo was not: {exc}.', 'warning')
            return redirect(back)

    db.session.commit()
    site_content.forget()
    flash(f'{name} {"added" if is_new else "saved"}. It is live in the moving bar.', 'success')
    return redirect(back)


@admin_bp.route('/website/sponsors/<int:sponsor_id>/delete', methods=['POST'])
@login_required
@permission_required('can_manage_settings')
def website_sponsor_delete(sponsor_id):
    sponsor = Sponsor.query.get_or_404(sponsor_id)
    if sponsor.logo:
        site_photos.delete_sponsor_logo(current_app.static_folder, sponsor.logo)
    name = sponsor.name
    db.session.delete(sponsor)
    db.session.commit()
    flash(f'{name} deleted.', 'success')
    return redirect(url_for('admin.website', tab='sponsors'))
