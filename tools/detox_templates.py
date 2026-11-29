"""One-off migration helper: strip the Padel House look from cloned templates.

Rewrites colours to Alpago tokens, flattens gradients, removes heavy shadows,
squares radii, calms font weights, converts physical (RTL-only) properties to
logical ones and renames branding. Run once per cloned template:

    py tools/detox_templates.py app/templates/admin/foo.html [...]
"""
import colorsys
import io
import re
import sys

TOKEN_MAP = {
    # Padel House orange family -> kummel
    'e57625': 'var(--alp-kummel)', 'cc6820': 'var(--alp-kummel)', 'c9621d': 'var(--alp-kummel)',
    'ff9051': 'var(--alp-kummel)', 'fd7e14': 'var(--alp-kummel)', 'f7931e': 'var(--alp-kummel)',
    'ff6b35': 'var(--alp-kummel)',
    # navy / purple / blue -> espresso
    '1a1a2e': 'var(--alp-espresso)', '16213e': 'var(--alp-espresso)', '0f3460': 'var(--alp-espresso)',
    '7c3aed': 'var(--alp-espresso)', '6f42c1': 'var(--alp-espresso)', '5b21b6': 'var(--alp-espresso)',
    '667eea': 'var(--alp-espresso)', '764ba2': 'var(--alp-espresso)', '3b82f6': 'var(--alp-espresso)',
    '0070d1': 'var(--alp-espresso)', '0d6efd': 'var(--alp-espresso)', '17a2b8': 'var(--alp-taupe)',
    '0dcaf0': 'var(--alp-taupe)', '212529': 'var(--alp-ink)', '343a40': 'var(--alp-espresso)',
    '2c3e50': 'var(--alp-espresso)', '333333': 'var(--alp-ink)', '333': 'var(--alp-ink)',
    '000': 'var(--alp-ink)', '000000': 'var(--alp-ink)', '111': 'var(--alp-ink)', '222': 'var(--alp-ink)',
    # status
    '28a745': 'var(--alp-success)', '198754': 'var(--alp-success)', '20c997': 'var(--alp-success)',
    '10b981': 'var(--alp-success)', '22c55e': 'var(--alp-success)', '059669': 'var(--alp-success)',
    '16a34a': 'var(--alp-success)', '218838': 'var(--alp-success-ink)', '155724': 'var(--alp-success-ink)',
    'd4edda': 'var(--alp-success-tint)', 'dcfce7': 'var(--alp-success-tint)', 'd1fae5': 'var(--alp-success-tint)',
    'dc3545': 'var(--alp-danger)', 'c82333': 'var(--alp-danger)', 'ef4444': 'var(--alp-danger)',
    'e74c3c': 'var(--alp-danger)', 'b91c1c': 'var(--alp-danger-ink)', 'dc2626': 'var(--alp-danger)',
    '721c24': 'var(--alp-danger-ink)', 'f8d7da': 'var(--alp-danger-tint)', 'fee2e2': 'var(--alp-danger-tint)',
    'fef2f2': 'var(--alp-danger-tint)', 'fff5f5': 'var(--alp-danger-tint)',
    'ffc107': 'var(--alp-warning)', 'fbbf24': 'var(--alp-warning)', 'eab308': 'var(--alp-warning)',
    'f59e0b': 'var(--alp-warning)', 'd97706': 'var(--alp-warning-ink)', 'e0a800': 'var(--alp-warning)',
    'fff3cd': 'var(--alp-warning-tint)', 'fef3c7': 'var(--alp-warning-tint)', 'fffbeb': 'var(--alp-warning-tint)',
    '856404': 'var(--alp-warning-ink)', 'fff8f0': 'var(--alp-warning-tint)', 'fff7ed': 'var(--alp-warning-tint)',
    # neutrals
    'f8f9fa': 'var(--alp-ivory-deep)', 'f4f6f9': 'var(--alp-ivory)', 'f1f3f5': 'var(--alp-ivory-deep)',
    'f3f4f6': 'var(--alp-ivory-deep)', 'f9fafb': 'var(--alp-ivory-deep)', 'fafafa': 'var(--alp-ivory-deep)',
    'f5f5f5': 'var(--alp-ivory-deep)', 'eee': 'var(--alp-ivory-deep)', 'eeeeee': 'var(--alp-ivory-deep)',
    'e9ecef': 'var(--alp-sand)', 'dee2e6': 'var(--alp-sand)', 'e5e7eb': 'var(--alp-sand)',
    'ced4da': 'var(--alp-sand)', 'd1d5db': 'var(--alp-sand)', 'ddd': 'var(--alp-sand)', 'dddddd': 'var(--alp-sand)',
    'ccc': 'var(--alp-sand)', 'e0e0e0': 'var(--alp-sand)',
    '6c757d': 'var(--alp-taupe-text)', 'adb5bd': 'var(--alp-taupe)', '6b7280': 'var(--alp-taupe-text)',
    '9ca3af': 'var(--alp-taupe)', '495057': 'var(--alp-taupe-text)', '666': 'var(--alp-taupe-text)',
    '666666': 'var(--alp-taupe-text)', '999': 'var(--alp-taupe)', '999999': 'var(--alp-taupe)',
    '374151': 'var(--alp-ink)', '1f2937': 'var(--alp-ink)', '111827': 'var(--alp-ink)', '4b5563': 'var(--alp-taupe-text)',
}
KEEP = {'fff', 'ffffff'}

RGB_TOKENS = {  # for rgba() conversions
    'kummel': (181, 157, 122), 'espresso': (58, 46, 37), 'success': (110, 127, 92),
    'danger': (154, 74, 60), 'warning': (184, 137, 62), 'taupe': (138, 122, 105), 'ink': (27, 26, 24),
}


def classify(r, g, b):
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    hue = h * 360
    if s < 0.28 or l > 0.93 or l < 0.08:
        if l > 0.9:
            return 'ivory'
        if l > 0.75:
            return 'sand'
        if l > 0.45:
            return 'taupe'
        return 'ink' if l < 0.2 else 'espresso'
    if hue < 18 or hue >= 330:
        return 'danger'
    if hue < 45:
        return 'kummel'
    if hue < 65:
        return 'warning'
    if hue < 170:
        return 'success'
    return 'espresso'


VAR_FOR = {'ivory': 'var(--alp-ivory-deep)', 'sand': 'var(--alp-sand)', 'taupe': 'var(--alp-taupe-text)',
           'ink': 'var(--alp-ink)', 'espresso': 'var(--alp-espresso)', 'danger': 'var(--alp-danger)',
           'kummel': 'var(--alp-kummel)', 'warning': 'var(--alp-warning)', 'success': 'var(--alp-success)'}


def hex_to_var(m):
    raw = m.group(1).lower()
    if raw in KEEP:
        return m.group(0)
    if raw in TOKEN_MAP:
        return TOKEN_MAP[raw]
    full = ''.join(c * 2 for c in raw) if len(raw) == 3 else raw
    if len(full) != 6:
        return m.group(0)
    r, g, b = int(full[0:2], 16), int(full[2:4], 16), int(full[4:6], 16)
    return VAR_FOR[classify(r, g, b)]


def rgba_to_token(m):
    r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
    a = m.group(4)
    if (r, g, b) in ((0, 0, 0), (255, 255, 255)):
        return m.group(0)
    kind = classify(r, g, b)
    rr, gg, bb = RGB_TOKENS.get(kind, RGB_TOKENS['taupe'] if kind in ('sand', 'ivory') else RGB_TOKENS['ink'])
    return f'rgba({rr}, {gg}, {bb}, {a})' if a else f'rgb({rr}, {gg}, {bb})'


def flatten_gradients(css):
    """linear/radial-gradient(...) -> first colour stop (handles nested parentheses)."""
    out, i = [], 0
    pat = re.compile(r'(?:repeating-)?(?:linear|radial)-gradient\(')
    while True:
        m = pat.search(css, i)
        if not m:
            out.append(css[i:])
            break
        out.append(css[i:m.start()])
        depth, j = 1, m.end()
        while j < len(css) and depth:
            depth += {'(': 1, ')': -1}.get(css[j], 0)
            j += 1
        inner = css[m.end():j - 1]
        parts, buf, d = [], '', 0
        for ch in inner:
            if ch == ',' and d == 0:
                parts.append(buf.strip()); buf = ''
                continue
            d += {'(': 1, ')': -1}.get(ch, 0)
            buf += ch
        parts.append(buf.strip())
        colour = None
        for p in parts:
            if re.match(r'(to\s|\d+deg|circle|ellipse|at\s)', p):
                continue
            colour = re.sub(r'\s+\d+(\.\d+)?%$', '', p).strip()
            break
        out.append(colour or 'transparent')
        i = j
    return ''.join(out)


def fix_css(css):
    css = flatten_gradients(css)
    css = re.sub(r'#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b', hex_to_var, css)
    css = re.sub(r'rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)', rgba_to_token, css)
    css = re.sub(r'background-image\s*:\s*(?!url|none)[^;"}]+', 'background-image: none', css)
    css = re.sub(r'box-shadow\s*:\s*[^;"}]+', 'box-shadow: none', css)
    css = re.sub(r'text-shadow\s*:\s*[^;"}]+', 'text-shadow: none', css)
    css = re.sub(r'backdrop-filter\s*:\s*[^;"}]+', 'backdrop-filter: none', css)

    def radius(m):
        val = m.group(1).strip()
        if val.endswith('%') or val in ('0', '0px'):
            return m.group(0)
        num = re.match(r'([\d.]+)(px|rem|em)', val)
        if not num:
            return m.group(0)
        px = float(num.group(1)) * (16 if num.group(2) != 'px' else 1)
        if px >= 30 and ' ' not in val:
            return 'border-radius: var(--alp-radius-pill)'
        return 'border-radius: var(--alp-radius)'
    css = re.sub(r'border-radius\s*:\s*([^;"}!]+)', radius, css)
    css = re.sub(r'font-weight\s*:\s*(600|700|800|900|bold|bolder)', 'font-weight: 500', css)
    css = re.sub(r"font-family\s*:\s*['\"]?(Cairo|Tajawal|Poppins|Inter)['\"]?[^;\"}]*", 'font-family: inherit', css)
    css = re.sub(r'transform\s*:\s*translateY\(\s*-\d+(\.\d+)?px\s*\)\s*(scale\([\d.]+\))?', 'transform: none', css)
    css = re.sub(r'transform\s*:\s*scale\(1\.0?\d+\)', 'transform: none', css)
    # RTL-first physical properties -> logical (right == start in the original RTL design)
    for phys, logical in (('border-right', 'border-inline-start'), ('border-left', 'border-inline-end'),
                          ('margin-right', 'margin-inline-start'), ('margin-left', 'margin-inline-end'),
                          ('padding-right', 'padding-inline-start'), ('padding-left', 'padding-inline-end')):
        css = re.sub(r'(?<![\w-])' + phys + r'(-color|-width|-style)?\s*:', lambda m, lg=logical: lg + (m.group(1) or '') + ':', css)
    css = re.sub(r'(?<![\w-])right\s*:\s*(?!auto)', 'inset-inline-start: ', css)
    css = re.sub(r'(?<![\w-])left\s*:\s*(?!auto)', 'inset-inline-end: ', css)
    css = re.sub(r'text-align\s*:\s*right', 'text-align: start', css)
    css = re.sub(r'text-align\s*:\s*left', 'text-align: end', css)
    css = re.sub(r'transition\s*:\s*all\s+[\d.]+s\s*(ease)?', 'transition: all var(--alp-dur-fast) var(--alp-ease)', css)
    return css


def detox(text, keep_black=False):
    # <style> blocks
    def style_block(m):
        return m.group(1) + fix_css(m.group(2)) + m.group(3)
    text = re.sub(r'(<style[^>]*>)(.*?)(</style>)', style_block, text, flags=re.S)
    # style="" attributes
    text = re.sub(r'style="([^"]*)"', lambda m: 'style="' + fix_css(m.group(1)) + '"', text)
    text = re.sub(r"style='([^']*)'", lambda m: "style='" + fix_css(m.group(1)) + "'", text)
    # Branding + Court concept (UI text only)
    text = text.replace('Padel House', 'Alpago').replace('PADEL HOUSE', 'ALPAGO').replace('padel-house', 'alpago')
    text = re.sub(r'(?<![\w.\'"])Stadiums(?![\w(])', 'Courts', text)
    text = re.sub(r'(?<![\w.\'"])Stadium(?![\w(.:\'"])', 'Court', text)
    text = text.replace(' bg-gradient', '')
    for flag in ('🇮🇶', '🇸🇦', '🇬🇧'):
        text = text.replace(flag, '')
    return text


if __name__ == '__main__':
    for path in sys.argv[1:]:
        src = io.open(path, encoding='utf-8').read()
        out = detox(src)
        if out != src:
            io.open(path, 'w', encoding='utf-8', newline='\n').write(out)
            print('detoxed', path)
        else:
            print('unchanged', path)
