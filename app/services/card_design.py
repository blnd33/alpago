"""Generative membership card art, QR code and barcode.

Every card is drawn from its own seed (Member.design_seed): a padel-inspired motif
(court lines, ball arcs, net mesh, spin trails or a rally of dots), its angle,
spacing, position and accent. The card type picks the colour family, so all cards
of a type belong together while no two cards are the same.
"""
import io
import math
import random
from xml.sax.saxutils import escape

from app.utils.brand import logo_group

PALETTES = {
    # Rank cards (metal look: a sheen and a double edge are added for these three)
    'silver':   ('#EEF0F2', '#A4ABB4', '#1E2328', '#5D6672', '#1E2328'),
    'gold':     ('#F3DFA2', '#B5862B', '#2B1F08', '#6E5011', '#2B1F08'),
    'platinum': ('#646C77', '#1B1F24', '#F3F4F6', '#D3D8DF', '#F3F4F6'),
    #          background from, to,  ink,       accent,    soft line
    'ivory':    ('#F7F3EC', '#E6DACA', '#3A2E25', '#B59D7A', '#3A2E25'),
    'espresso': ('#3A2E25', '#1E1712', '#F7F3EC', '#C9AE85', '#F7F3EC'),
    'kummel':   ('#BFA684', '#8A7152', '#FFFDF8', '#3A2E25', '#FFFDF8'),
    'olive':    ('#66734F', '#3A4430', '#F4F1E8', '#D6C99E', '#F4F1E8'),
    'clay':     ('#AE7459', '#774634', '#FBF4EE', '#F2D2B8', '#FBF4EE'),
    'night':    ('#242A38', '#0D1016', '#ECE6DA', '#9DB0CB', '#ECE6DA'),
}
STYLE_NAMES = {'silver': 'Silver', 'gold': 'Gold', 'platinum': 'Platinum', 'ivory': 'Ivory', 'espresso': 'Espresso', 'kummel': 'Kummel', 'olive': 'Olive', 'clay': 'Clay', 'night': 'Night'}

W, H = 856, 540  # ISO card ratio
METALLIC = ('silver', 'gold', 'platinum')


def _court(r, soft, accent):
    """Padel court lines seen from above, rotated and cropped."""
    ang = r.uniform(-28, 28)
    scale = r.uniform(1.1, 1.7)
    cx, cy = r.uniform(420, 720), r.uniform(150, 400)
    w, h = 300 * scale, 600 * scale
    x, y = -w / 2, -h / 2
    sw = r.uniform(2.2, 3.4)
    lines = [f'<rect x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{h:.0f}" />',
             f'<line x1="{x:.0f}" y1="0" x2="{x + w:.0f}" y2="0" stroke-width="{sw * 1.8:.1f}" />',
             f'<line x1="{x:.0f}" y1="{-h * 0.35:.0f}" x2="{x + w:.0f}" y2="{-h * 0.35:.0f}" />',
             f'<line x1="{x:.0f}" y1="{h * 0.35:.0f}" x2="{x + w:.0f}" y2="{h * 0.35:.0f}" />',
             f'<line x1="0" y1="{-h * 0.35:.0f}" x2="0" y2="{h * 0.35:.0f}" />']
    return (f'<g transform="translate({cx:.0f} {cy:.0f}) rotate({ang:.1f})" fill="none" stroke="{soft}" '
            f'stroke-opacity="{r.uniform(.16, .26):.2f}" stroke-width="{sw:.1f}">' + ''.join(lines) + '</g>'
            + f'<circle cx="{cx + r.uniform(-60, 60):.0f}" cy="{cy + r.uniform(-80, 80):.0f}" r="{r.uniform(10, 16):.0f}" fill="{accent}" fill-opacity=".9"/>')


def _arcs(r, soft, accent):
    """Concentric arcs like the seam of a padel ball."""
    cx, cy = r.uniform(560, 900), r.uniform(-60, 600)
    n = r.randint(7, 12)
    gap = r.uniform(22, 36)
    out = [f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="{40 + i * gap:.0f}" fill="none" stroke="{accent if i == n // 2 else soft}" '
           f'stroke-opacity="{(.75 if i == n // 2 else r.uniform(.10, .22)):.2f}" stroke-width="{(3.2 if i == n // 2 else 1.6):.1f}"/>'
           for i in range(n)]
    return ''.join(out)


def _mesh(r, soft, accent):
    """A net mesh fading across the card."""
    step = r.uniform(26, 40)
    ang = r.choice([-1, 1]) * r.uniform(30, 55)
    lines = []
    for i in range(-30, 40):
        x = i * step
        lines.append(f'<line x1="{x:.0f}" y1="-400" x2="{x:.0f}" y2="1000"/>')
    mesh = (f'<g transform="rotate({ang:.0f} {W / 2} {H / 2})" stroke="{soft}" stroke-width="1.1">' + ''.join(lines) + '</g>'
            f'<g transform="rotate({ang + 90:.0f} {W / 2} {H / 2})" stroke="{soft}" stroke-width="1.1">' + ''.join(lines) + '</g>')
    band_y = r.uniform(140, 380)
    return (f'<g mask="url(#fade)" stroke-opacity="{r.uniform(.10, .18):.2f}">{mesh}</g>'
            f'<rect x="0" y="{band_y:.0f}" width="{W}" height="{r.uniform(5, 9):.0f}" fill="{accent}" fill-opacity=".55"/>')


def _trails(r, soft, accent):
    """Curved shot trails, like the path of a lob."""
    out = []
    for i in range(r.randint(5, 8)):
        x0, y0 = r.uniform(-80, 300), r.uniform(380, 620)
        x1, y1 = r.uniform(300, 650), r.uniform(-140, 160)
        x2, y2 = r.uniform(700, 940), r.uniform(220, 560)
        out.append(f'<path d="M{x0:.0f} {y0:.0f} Q{x1:.0f} {y1:.0f} {x2:.0f} {y2:.0f}" fill="none" '
                   f'stroke="{accent if i == 0 else soft}" stroke-opacity="{(.8 if i == 0 else r.uniform(.08, .2)):.2f}" '
                   f'stroke-width="{(3 if i == 0 else r.uniform(1.2, 2.4)):.1f}" stroke-linecap="round"/>')
    return ''.join(out)


def _rally(r, soft, accent):
    """A rally of balls of different sizes."""
    out = []
    for _ in range(r.randint(18, 30)):
        x, y = r.uniform(380, 860), r.uniform(-20, 560)
        rad = r.choice([3, 4, 6, 9, 14, 22])
        out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{rad}" fill="none" stroke="{soft}" '
                   f'stroke-opacity="{r.uniform(.12, .3):.2f}" stroke-width="1.5"/>')
    out.append(f'<circle cx="{r.uniform(520, 780):.0f}" cy="{r.uniform(120, 420):.0f}" r="{r.uniform(26, 40):.0f}" '
               f'fill="{accent}" fill-opacity=".85"/>')
    return ''.join(out)


MOTIFS = (_court, _arcs, _mesh, _trails, _rally)


def card_svg(member, plan_name=None, site_name='Alpago', show_balance=False, uid=None):
    """The card face as inline SVG (fonts come from the page)."""
    style = getattr(member, 'style', None) or 'espresso'
    bg1, bg2, ink, accent, soft = PALETTES.get(style, PALETTES['espresso'])
    r = random.Random(int(member.design_seed or 0))
    motif = MOTIFS[r.randrange(len(MOTIFS))]
    second = MOTIFS[r.randrange(len(MOTIFS))] if r.random() < .35 else None
    grad_angle = r.uniform(0, 360)
    uid = uid or f'c{member.id or 0}'
    art = motif(r, soft, accent) + (second(r, soft, accent) if second and second is not motif else '')
    art = art.replace('url(#fade)', f'url(#{uid}m)')
    sheen = ''
    if style in METALLIC:
        # brushed-metal light: two soft diagonal highlights and a fine inner double edge
        sheen = (f'<rect width="{W}" height="{H}" fill="url(#{uid}h)"/>'
                 f'<rect x="14" y="14" width="{W - 28}" height="{H - 28}" rx="24" fill="none" stroke="{accent}" stroke-opacity=".55" stroke-width="1.5"/>'
                 f'<rect x="22" y="22" width="{W - 44}" height="{H - 44}" rx="18" fill="none" stroke="{accent}" stroke-opacity=".3" stroke-width="1"/>')
    since = member.joined_at.strftime('%Y') if getattr(member, 'joined_at', None) else ''
    name = escape(member.name or '')
    plan = escape((plan_name or (member.plan.name if getattr(member, 'plan', None) else 'Member')).upper())
    number = escape(member.card_number or '')
    balance = (f'<text x="788" y="458" text-anchor="end" font-size="40" font-family="Cormorant Garamond, Georgia, serif" '
               f'fill="{ink}">{int(member.balance or 0):,}<tspan font-size="18" dx="6" letter-spacing="2">IQD</tspan></text>'
               ) if show_balance else ''
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" class="alp-card-art" role="img"
  aria-label="{escape(site_name)} membership card {number}">
  <defs>
    <linearGradient id="{uid}g" gradientTransform="rotate({grad_angle:.0f} .5 .5)">
      <stop offset="0" stop-color="{bg1}"/><stop offset="1" stop-color="{bg2}"/>
    </linearGradient>
    <linearGradient id="{uid}f" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".55" stop-color="#fff" stop-opacity="1"/></linearGradient>
    <mask id="{uid}m"><rect width="{W}" height="{H}" fill="url(#{uid}f)"/></mask>
    <radialGradient id="{uid}s" cx="0" cy="1" r="1" gradientTransform="translate(0 0) scale(.85 1)">
      <stop offset="0" stop-color="{bg2}" stop-opacity=".92"/><stop offset=".55" stop-color="{bg2}" stop-opacity=".6"/>
      <stop offset="1" stop-color="{bg2}" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="{uid}h" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#fff" stop-opacity="0"/><stop offset=".28" stop-color="#fff" stop-opacity=".38"/>
      <stop offset=".36" stop-color="#fff" stop-opacity="0"/><stop offset=".62" stop-color="#fff" stop-opacity="0"/>
      <stop offset=".7" stop-color="#fff" stop-opacity=".22"/><stop offset=".8" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <clipPath id="{uid}c"><rect width="{W}" height="{H}" rx="34"/></clipPath>
  </defs>
  <g clip-path="url(#{uid}c)">
    <rect width="{W}" height="{H}" fill="url(#{uid}g)"/>
    {art}
    <rect width="{W}" height="{H}" fill="url(#{uid}s)"/>
    {sheen}
    <rect width="{W}" height="{H}" rx="34" fill="none" stroke="{ink}" stroke-opacity=".12" stroke-width="2"/>
  </g>
  {logo_group(68, 70, 42, ink)}
  <text x="788" y="100" text-anchor="end" font-size="{24 if style in METALLIC else 15}" letter-spacing="{8 if style in METALLIC else 5}" font-family="Jost, Helvetica, sans-serif" fill="{accent}">{plan}</text>
  {balance}
  <text x="68" y="404" font-size="40" font-family="Cormorant Garamond, Georgia, serif" fill="{ink}">{name}</text>
  <text x="68" y="458" font-size="20" letter-spacing="5" font-family="Jost, Helvetica, sans-serif" fill="{ink}" fill-opacity=".8">{number}</text>
  <text x="68" y="492" font-size="13" letter-spacing="4" font-family="Jost, Helvetica, sans-serif" fill="{ink}" fill-opacity=".55">MEMBER SINCE {since}</text>
</svg>'''


def qr_svg(data, dark='#3A2E25', scale=6):
    import segno
    return segno.make(data, error='m').svg_inline(scale=scale, dark=dark, light=None, border=2)


def barcode_svg(data):
    """Code 128 for 1-D laser scanners (most POS scanners cannot read QR codes from a phone)."""
    import barcode
    from barcode.writer import SVGWriter
    buf = io.BytesIO()
    barcode.get('code128', data, writer=SVGWriter()).write(
        buf, options={'module_height': 12.0, 'module_width': 0.32, 'quiet_zone': 2.0, 'font_size': 0,
                      'text_distance': 1.0, 'background': 'rgba(0,0,0,0)', 'foreground': '#3A2E25'})
    svg = buf.getvalue().decode('utf-8')
    return svg[svg.index('<svg'):]
