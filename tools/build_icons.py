"""Build app/static/css/icons.css — a subset of the self-hosted Lucide icon font.

* `icon-<lucide-name>` classes are generated for every icon used in templates/JS.
* Legacy Font Awesome classes (`fas fa-calendar` …) are mapped onto Lucide
  line icons, so older markup and JS-generated HTML render thin-line icons too.

Run after adding icons:  py tools/build_icons.py
Needs lucide.css (from the lucide-static npm package) next to the font, see
LUCIDE_CSS below; the font itself lives in app/static/fonts/lucide.woff2.
"""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
LUCIDE_CSS = os.path.join(ROOT, 'tools', 'lucide-codepoints.css')
OUT = os.path.join(ROOT, 'app', 'static', 'css', 'icons.css')

FA_TO_LUCIDE = {
    'save': 'save', 'floppy-disk': 'save', 'check': 'check', 'spinner': 'loader-circle',
    'circle-notch': 'loader-circle', 'check-circle': 'circle-check', 'circle-check': 'circle-check',
    'times': 'x', 'xmark': 'x', 'close': 'x', 'clock': 'clock', 'trash': 'trash-2', 'trash-alt': 'trash-2',
    'trash-can': 'trash-2', 'money-bill-wave': 'banknote', 'money-bill': 'banknote', 'futbol': 'land-plot',
    'table-tennis-paddle-ball': 'land-plot', 'table-tennis': 'land-plot', 'edit': 'pen-line', 'pen': 'pen-line',
    'pencil': 'pen-line', 'pencil-alt': 'pen-line', 'credit-card': 'credit-card', 'box': 'package',
    'search': 'search', 'magnifying-glass': 'search', 'plus': 'plus', 'minus': 'minus', 'gamepad': 'gamepad-2',
    'eye': 'eye', 'eye-slash': 'eye-off', 'file-invoice-dollar': 'receipt-text', 'file-invoice': 'receipt-text',
    'barcode': 'barcode', 'user-clock': 'hourglass', 'rotate-left': 'rotate-ccw', 'arrow-rotate-left': 'rotate-ccw',
    'undo': 'undo-2', 'undo-alt': 'undo-2', 'redo': 'redo-2', 'exclamation-triangle': 'triangle-alert',
    'triangle-exclamation': 'triangle-alert', 'calendar': 'calendar', 'calendar-alt': 'calendar-days',
    'calendar-day': 'calendar-days', 'calendar-days': 'calendar-days', 'calendar-check': 'calendar-check',
    'calendar-plus': 'calendar-plus', 'calendar-week': 'calendar-range', 'calendar-times': 'calendar-x',
    'shopping-bag': 'shopping-bag', 'shopping-basket': 'shopping-basket', 'shopping-cart': 'shopping-cart',
    'chair': 'armchair', 'arrow-right': 'arrow-right', 'arrow-left': 'arrow-left', 'arrow-up': 'arrow-up',
    'arrow-down': 'arrow-down', 'wallet': 'wallet', 'receipt': 'receipt', 'bolt': 'zap', 'times-circle': 'circle-x',
    'circle-xmark': 'circle-x', 'play': 'play', 'play-circle': 'circle-play', 'pause': 'pause', 'stop': 'square',
    'info-circle': 'info', 'circle-info': 'info', 'info': 'info', 'crown': 'crown', 'cash-register': 'monitor-check',
    'user': 'user', 'user-circle': 'circle-user', 'tags': 'tags', 'tag': 'tag', 'right-left': 'arrow-right-left',
    'exchange-alt': 'arrow-right-left', 'money-bill-transfer': 'arrow-right-left', 'phone': 'phone',
    'phone-alt': 'phone', 'filter': 'filter', 'cog': 'settings', 'gear': 'settings', 'cogs': 'settings-2',
    'utensils': 'utensils', 'coffee': 'coffee', 'stopwatch': 'timer', 'hourglass-half': 'hourglass',
    'list': 'list', 'list-ul': 'list', 'list-alt': 'list', 'home': 'house', 'house': 'house',
    'folder-open': 'folder-open', 'folder': 'folder', 'desktop': 'monitor', 'chart-bar': 'chart-column',
    'chart-line': 'chart-line', 'chart-pie': 'chart-pie', 'car': 'car', 'archive': 'archive', 'box-archive': 'archive',
    'users-cog': 'user-cog', 'user-cog': 'user-cog', 'users': 'users', 'user-shield': 'shield-check',
    'shield-alt': 'shield', 'shield-halved': 'shield', 'sun': 'sun', 'moon': 'moon', 'sticky-note': 'sticky-note',
    'note-sticky': 'sticky-note', 'sliders': 'sliders-horizontal', 'sliders-h': 'sliders-horizontal',
    'sign-out-alt': 'log-out', 'right-from-bracket': 'log-out', 'sign-in-alt': 'log-in', 'print': 'printer',
    'plus-circle': 'circle-plus', 'circle-plus': 'circle-plus', 'minus-circle': 'circle-minus', 'infinity': 'infinity',
    'inbox': 'inbox', 'globe': 'globe', 'check-double': 'check-check', 'bell': 'bell', 'bell-slash': 'bell-off',
    'user-tie': 'user-round', 'user-plus': 'user-plus', 'user-tag': 'contact', 'th': 'layout-grid',
    'th-large': 'layout-grid', 'border-all': 'layout-grid', 'lock': 'lock', 'unlock': 'lock-open',
    'layer-group': 'layers', 'history': 'history', 'clock-rotate-left': 'history', 'hand-pointer': 'pointer',
    'hand-holding-usd': 'hand-coins', 'hand-holding-dollar': 'hand-coins', 'flag-checkered': 'flag',
    'external-link-alt': 'external-link', 'external-link': 'external-link', 'exclamation-circle': 'circle-alert',
    'circle-exclamation': 'circle-alert', 'exclamation': 'circle-alert', 'ban': 'ban', 'whatsapp': 'message-circle',
    'truck': 'truck', 'toggle-on': 'toggle-right', 'toggle-off': 'toggle-left', 'sync': 'refresh-cw',
    'sync-alt': 'refresh-cw', 'rotate': 'refresh-cw', 'share-alt': 'share-2', 'share': 'share-2',
    'sack-dollar': 'piggy-bank', 'question-circle': 'circle-help', 'circle-question': 'circle-help',
    'power-off': 'power', 'percent': 'percent', 'percentage': 'percent', 'instagram': 'instagram',
    'facebook': 'facebook', 'facebook-f': 'facebook', 'twitter': 'twitter', 'tiktok': 'music-2', 'hashtag': 'hash',
    'eraser': 'eraser', 'envelope': 'mail', 'download': 'download', 'upload': 'upload', 'copy': 'copy',
    'comment-dots': 'message-square-more', 'comment': 'message-square', 'coins': 'coins', 'calculator': 'calculator',
    'boxes': 'boxes', 'box-open': 'package-open', 'balance-scale': 'scale', 'scale-balanced': 'scale',
    'map-marker-alt': 'map-pin', 'location-dot': 'map-pin', 'image': 'image', 'images': 'images', 'camera': 'camera',
    'star': 'star', 'heart': 'heart', 'link': 'link', 'qrcode': 'qr-code', 'file-excel': 'file-spreadsheet',
    'file-export': 'file-output', 'file-alt': 'file-text', 'file': 'file', 'chevron-left': 'chevron-left',
    'chevron-right': 'chevron-right', 'chevron-up': 'chevron-up', 'chevron-down': 'chevron-down',
    'angle-left': 'chevron-left', 'angle-right': 'chevron-right', 'angle-down': 'chevron-down',
    'angle-up': 'chevron-up', 'caret-down': 'chevron-down', 'bars': 'menu', 'ellipsis-v': 'ellipsis-vertical',
    'ellipsis-h': 'ellipsis', 'key': 'key-round', 'trophy': 'trophy', 'medal': 'medal', 'graduation-cap': 'graduation-cap',
    'dumbbell': 'dumbbell', 'running': 'activity', 'store': 'store', 'gift': 'gift', 'percent-sign': 'percent',
    'circle': 'circle', 'dot-circle': 'circle-dot', 'square': 'square', 'check-square': 'square-check',
    'calendar-from-day': 'calendar-days', 'mobile-alt': 'smartphone', 'wifi': 'wifi', 'cloud': 'cloud',
    'database': 'database', 'server': 'server', 'plug': 'plug', 'reply': 'reply', 'paper-plane': 'send',
    'utensil-spoon': 'utensils', 'mug-hot': 'coffee', 'glass-water': 'cup-soda', 'burger': 'sandwich',
}

SIZE_CLASSES = {'xs': '.75em', 'sm': '.875em', 'lg': '1.25em', '1x': '1em', '2x': '2em', '3x': '3em',
                '4x': '4em', '5x': '5em'}
NON_ICON = set(SIZE_CLASSES) | {'spin', 'pulse', 'fw', 'solid', 'regular', 'brands', 'light', 'beat', 'flip',
                                'rotate-90', 'rotate-180', 'rotate-270', 'flip-horizontal', 'border', 'inverse',
                                'stack', 'stack-1x', 'stack-2x', 'li', 'ul', 'arrow-'}


def load_codepoints():
    if not os.path.exists(LUCIDE_CSS):
        sys.exit(f'Missing {LUCIDE_CSS}')
    css = open(LUCIDE_CSS, encoding='utf-8').read()
    return dict(re.findall(r'\.icon-([a-z0-9-]+):before\s*\{\s*content:\s*"\\([0-9a-f]+)"', css))


def scan_usage():
    fa, lu = set(), set()
    for base in ('app/templates', 'app/static/js', 'app/models', 'app/routes'):
        for dirpath, _, files in os.walk(os.path.join(ROOT, base)):
            for f in files:
                if not f.endswith(('.html', '.js', '.py')):
                    continue
                text = open(os.path.join(dirpath, f), encoding='utf-8', errors='ignore').read()
                fa.update(re.findall(r'\bfa-([a-z0-9-]+)', text))
                lu.update(re.findall(r'\bicon-([a-z0-9-]+)', text))
                # icon names passed as arguments: nav('admin.x', 'land-plot', ...), data-icon="x", icon='x'
                lu.update(re.findall(r"nav\('[^']+',\s*'([a-z0-9-]+)'", text))
                lu.update(re.findall(r'data-icon="([a-z0-9-]+)"', text))
                lu.update(re.findall(r"\bicon\s*=\s*'([a-z0-9-]+)'", text))
    return fa, lu


def main():
    cps = load_codepoints()
    fa_used, lucide_used = scan_usage()
    out = ['/* Generated by tools/build_icons.py — do not edit by hand. Lucide (ISC License). */',
           '@font-face{font-family:"lucide";src:url("../fonts/lucide.woff2") format("woff2");'
           'font-display:block;font-weight:normal;font-style:normal}',
           '.icon,[class^="icon-"],[class*=" icon-"],.fa,.fas,.far,.fab,.fal,.fa-solid,.fa-regular,.fa-brands,.fa-light'
           '{font-family:"lucide"!important;font-style:normal;font-weight:normal!important;font-variant:normal;'
           'text-transform:none;letter-spacing:0;line-height:1;display:inline-block;vertical-align:-.125em;'
           '-webkit-font-smoothing:antialiased;-moz-osx-font-smoothing:grayscale;speak:never}',
           '.fa-fw{width:1.25em;text-align:center}',
           '.fa-spin,.icon-spin{animation:alp-spin 1.1s linear infinite}',
           '@keyframes alp-spin{to{transform:rotate(360deg)}}',
           '@media (prefers-reduced-motion:reduce){.fa-spin,.icon-spin{animation-duration:3s}}',
           '[dir="rtl"] .fa-arrow-right,[dir="rtl"] .fa-arrow-left,[dir="rtl"] .icon-arrow-right,'
           '[dir="rtl"] .icon-arrow-left,[dir="rtl"] .icon-chevron-right,[dir="rtl"] .icon-chevron-left,'
           '[dir="rtl"] .fa-chevron-right,[dir="rtl"] .fa-chevron-left{transform:scaleX(-1)}']
    for k, v in SIZE_CLASSES.items():
        out.append(f'.fa-{k}{{font-size:{v}}}')
    missing = []
    for name in sorted(fa_used):
        if name in NON_ICON or name.endswith('-'):
            continue
        target = FA_TO_LUCIDE.get(name, name)
        cp = cps.get(target)
        if not cp:
            missing.append(f'fa-{name} -> {target}')
            cp = cps['circle']
        out.append(f'.fa-{name}:before{{content:"\\{cp}"}}')
    for name in sorted(lucide_used):
        if name == 'spin':
            continue
        cp = cps.get(name)
        if not cp:
            if not name[0].isdigit() and name not in ('sm', 'lg'):
                missing.append(f'icon-{name}')
            continue
        out.append(f'.icon-{name}:before{{content:"\\{cp}"}}')
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(out) + '\n')
    print(f'icons.css: {len(fa_used)} fa classes, {len(lucide_used)} lucide classes')
    if missing:
        print('Unmapped (fallback glyph used):', ', '.join(missing))


if __name__ == '__main__':
    main()
