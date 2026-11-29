"""Generate placeholder PWA icons / favicons (monogram "A") in the Alpago palette.

Replace with icons cut from the official logo when it arrives:
    py tools/make_icons.py path/to/CormorantGaramond.(ttf|woff)
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
OUT = os.path.join(ROOT, 'app', 'static', 'icons')
ESPRESSO, IVORY, KUMMEL = (58, 46, 37), (247, 243, 236), (181, 157, 122)


def monogram(size, font_path, pad_ratio=0.0, bg=ESPRESSO, fg=IVORY, line=True, transparent=False):
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0) if transparent else bg + (255,))
    d = ImageDraw.Draw(img)
    inner = size * (1 - pad_ratio * 2)
    font = ImageFont.truetype(font_path, int(inner * 0.62))
    text = 'A'
    l, t, r, b = d.textbbox((0, 0), text, font=font)
    w, h = r - l, b - t
    x = (size - w) / 2 - l
    y = (size - h) / 2 - t - (inner * 0.05 if line else 0)
    d.text((x, y), text, font=font, fill=fg + (255,))
    if line:
        lw = inner * 0.30
        ly = y + t + h + inner * 0.09
        d.rectangle([(size - lw) / 2, ly, (size + lw) / 2, ly + max(1, size / 96)], fill=KUMMEL + (255,))
    return img


def main(font_path):
    os.makedirs(OUT, exist_ok=True)
    for s in (72, 96, 128, 144, 152, 192, 384, 512):
        monogram(s, font_path).save(os.path.join(OUT, f'icon-{s}.png'), optimize=True)
    monogram(512, font_path, pad_ratio=0.12).save(os.path.join(OUT, 'icon-maskable-512.png'), optimize=True)
    monogram(72, font_path, line=False, transparent=True, fg=(255, 255, 255)).save(os.path.join(OUT, 'badge-72.png'))
    monogram(32, font_path, line=False).save(os.path.join(OUT, 'favicon-32.png'))
    monogram(180, font_path).save(os.path.join(OUT, 'apple-touch-icon.png'))
    monogram(48, font_path, line=False).save(os.path.join(ROOT, 'app', 'static', 'favicon.ico'),
                                              sizes=[(16, 16), (32, 32), (48, 48)])
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
           '<rect width="64" height="64" fill="#3A2E25"/>'
           '<text x="32" y="44" text-anchor="middle" font-family="Cormorant Garamond, Georgia, serif" '
           'font-size="40" fill="#F7F3EC">A</text>'
           '<rect x="24" y="50" width="16" height="1.2" fill="#B59D7A"/></svg>')
    with open(os.path.join(OUT, 'favicon.svg'), 'w', encoding='utf-8') as fh:
        fh.write(svg)
    print('icons written to', OUT)


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'tools', 'CormorantGaramond-Light.woff'))
