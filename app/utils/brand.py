"""The Alpago logo as data, for places that draw it themselves (card SVGs, PDFs).

Templates use partials/wordmark.html instead. The shape lives in one file:
static/img/brand/alpago-logo.svg (traced from the client's logo).
"""
import os
import re
from functools import lru_cache

LOGO_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'img', 'brand', 'alpago-logo.svg')
VIEWBOX = (4.0, 4.0, 280.3, 84.1)   # x, y, width, height of the logo's ink
RATIO = VIEWBOX[2] / VIEWBOX[3]     # width / height


@lru_cache(maxsize=1)
def logo_path():
    """The `d` attribute of the logo path."""
    with open(LOGO_FILE, encoding='utf-8') as fh:
        return re.search(r' d="([^"]+)"', fh.read()).group(1)


def logo_group(x, y, height, fill):
    """An SVG <g> drawing the logo with its top-left at (x, y) and the given height."""
    k = height / VIEWBOX[3]
    return (f'<g transform="translate({x:.2f} {y:.2f}) scale({k:.4f}) translate({-VIEWBOX[0]} {-VIEWBOX[1]})">'
            f'<path fill="{fill}" fill-rule="evenodd" d="{logo_path()}"/></g>')


def logo_svg(fill):
    """A standalone SVG document of the logo in one colour (for PDFs and images)."""
    x, y, w, h = VIEWBOX
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x} {y} {w} {h}" width="{w}" height="{h}">'
            f'<path fill="{fill}" fill-rule="evenodd" d="{logo_path()}"/></svg>')
