"""Website content the admin can edit (Admin > Website).

Texts: every key of SITE_STRINGS can be overridden per language in the
site_text table; an empty value means "use the built-in text".
Options: brand colours, home sections on/off and the announcement bar.

Everything is read once per request and kept on flask.g. If the tables do not
exist yet (database not upgraded), the site silently uses the defaults.
"""
import os
import re

from flask import g, has_app_context

from app.translations_site import SITE_STRINGS

LANGS = ('en', 'ar', 'ku')

# Brand colours: (option key, label, default, help)
COLORS = (
    ('color_primary', 'Primary (terracotta)', '#B4532F', 'Buttons, coloured bands, labels and accents. Keep it dark enough for white button text to read easily.'),
    ('color_bg', 'Background (off-white)', '#F6F1EA', 'Page background. Soft fills and lines are mixed from it.'),
    ('color_dark', 'Secondary (black)', '#161412', 'Headings, text, the footer and the announcement bar.'),
)
HEX = re.compile(r'^#[0-9a-fA-F]{6}$')

# Home page sections that can be switched off: (key, label)
HOME_SECTIONS = (
    ('price', 'Price line in the first screen'),
    ('doors', 'Tiles under the first screen (courts, academy, tournaments, store, membership)'),
    ('intro', 'Statement ("Alpago is built around three things…")'),
    ('courts', 'Courts'),
    ('academy', 'Academy'),
    ('lounge', 'Lounge'),
    ('plan', 'Plan your visit (hours, price, quiet hours)'),
    ('visit', 'Find us'),
)

PLACEHOLDER = re.compile(r'\{[a-z_]+\}')

# Names for the '# ---- x ----' groups of translations_site.py, as shown in Admin > Website.
GROUP_NAMES = {
    'shell': 'Header, menu, footer & moving bar',
    'home': 'Home page',
    'the club': 'The club page',
    'visit': 'Visit us page',
    'membership': 'Membership page',
    'booking': 'Booking',
    'confirmation': 'Booking confirmation',
    'store': 'Store',
    'placeholder pages': 'Coming soon page',
    'extras': 'Extras',
}


def _load():
    if not has_app_context():
        return {'texts': {}, 'opts': {}}
    cached = getattr(g, '_site_content', None)
    if cached is not None:
        return cached
    data = {'texts': {}, 'opts': {}}
    try:
        from app.models.site_content import SiteText, SiteOption
        for row in SiteText.query.all():
            data['texts'][row.key] = {'en': row.en, 'ar': row.ar, 'ku': row.ku}
        for row in SiteOption.query.all():
            data['opts'][row.key] = row.value
    except Exception:
        from app import db
        db.session.rollback()
    g._site_content = data
    return data


def forget():
    """Drop the per-request cache after a save."""
    if has_app_context():
        g.pop('_site_content', None)
        g.pop('_site_sponsors', None)


def text(key, lang):
    """The admin's text for key/lang, or None to use the built-in one."""
    row = _load()['texts'].get(key)
    if row:
        value = row.get(lang)
        if value and value.strip():
            return value
    return None


def opt(key, default=None):
    value = _load()['opts'].get(key)
    return default if value in (None, '') else value


def colors():
    out = {}
    for key, _label, default, _help in COLORS:
        value = opt(key, default)
        out[key] = value if HEX.match(value or '') else default
    return out


def section_on(name):
    hidden = (opt('hidden_sections', '') or '').split(',')
    return name not in hidden


def bar_on():
    return opt('bar_on', '1') == '1'


def hero_video():
    """The home page video ({'main', 'small', 'poster', 'tint'}) or None when switched off or missing."""
    if opt('hero_video', '1') != '1':
        return None
    from flask import current_app
    from app.utils.site_photos import video_urls
    urls = video_urls(current_app.static_folder)
    if urls:
        urls['tint'] = opt('hero_video_tint', '1') == '1'
        urls['rotate'] = opt('hero_video_rotate', '1') == '1'
        urls['start'], urls['end'] = video_segment()
    return urls


# The built-in clip zooms out from the court; 0–7.5 s is the part where only the court fills the frame.
VIDEO_START, VIDEO_END = 0.0, 7.5


def video_segment():
    """(start, end) in seconds of the part of the home video that loops; end 0 = the whole video."""
    def num(key, default):
        try:
            return max(0.0, round(float(opt(key, default)), 2))
        except (TypeError, ValueError):
            return default
    start, end = num('hero_video_start', VIDEO_START), num('hero_video_end', VIDEO_END)
    if end and end <= start:
        end = 0.0
    return start, end


def placeholders(value):
    return set(PLACEHOLDER.findall(value or ''))


def _groups():
    """Group SITE_STRINGS keys by the '# ---- name ----' comments in translations_site.py."""
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'translations_site.py')
    groups, current = [], None
    key_re = re.compile(r"^\s*'([a-z0-9_]+)':\s*\(")
    head_re = re.compile(r'^\s*#\s*-+\s*(.+?)\s*-+\s*$')
    try:
        with open(path, encoding='utf-8') as fh:
            for line in fh:
                m = head_re.match(line)
                if m:
                    raw = m.group(1).strip().lower()
                    current = [GROUP_NAMES.get(raw, raw.capitalize()), []]
                    groups.append(current)
                    continue
                m = key_re.match(line)
                if m and m.group(1) in SITE_STRINGS:
                    if current is None:
                        current = ['General', []]
                        groups.append(current)
                    current[1].append(m.group(1))
    except OSError:
        groups = [['Website', list(SITE_STRINGS)]]
    seen = {k for _, keys in groups for k in keys}
    rest = [k for k in SITE_STRINGS if k not in seen]
    if rest:
        groups.append(['Other', rest])
    return [(name, keys) for name, keys in groups if keys]


GROUPS = _groups()


def sponsors():
    """Active sponsors for the moving bar, in their chosen order (cached per request)."""
    if not has_app_context():
        return []
    cached = getattr(g, '_site_sponsors', None)
    if cached is not None:
        return cached
    rows = []
    try:
        from app.models.site_content import Sponsor
        rows = (Sponsor.query.filter_by(is_active=True)
                .order_by(Sponsor.sort_order, Sponsor.id).all())
    except Exception:
        from app import db
        db.session.rollback()
    g._site_sponsors = rows
    return rows
