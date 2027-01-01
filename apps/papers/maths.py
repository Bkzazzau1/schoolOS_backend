"""Maths drawn for print: TeX becomes vector shapes (SVG, with ziamath and its STIX Two Math font, SIL Open Font
License), placed in the PDF as pictures, so fractions, roots and powers print as in a textbook, sharp at any size.

Maths is drawn in display style (a fraction is full size), as the app's preview draws it. ziamath is imported only
when a PDF is made, and `available()` says whether this server has it.
"""

import base64
import functools
import re
from dataclasses import dataclass


class MathsUnavailable(Exception):
    """This server cannot draw maths (ziamath is not installed)."""


@dataclass(frozen=True)
class Drawn:
    #: The drawing, as a data: address for an <img>.
    uri: str
    width_pt: float
    height_pt: float
    #: How far it reaches below the line the words sit on.
    depth_pt: float


_SIZE = re.compile(r'width="([\d.]+)" height="([\d.]+)" viewBox="([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)"')


def _ziamath():
    try:
        import ziamath
    except ImportError as error:
        raise MathsUnavailable(str(error))
    return ziamath


def available() -> bool:
    try:
        _ziamath()
    except MathsUnavailable:
        return False
    return True


@functools.lru_cache(maxsize=4096)
def draw(tex: str, size_pt: float) -> Drawn | None:
    """The maths at this type size, or None if it cannot be drawn (it is then printed as its TeX)."""
    ziamath = _ziamath()
    try:
        svg = ziamath.Latex(tex, size=size_pt, color="#000000").svg()
    except Exception:  # noqa: BLE001 - ziamath raises many kinds; any of them means "cannot draw this"
        return None
    found = _SIZE.search(svg)
    if found is None:
        return None
    width, height, _x, min_y = (float(found.group(i)) for i in (1, 2, 3, 4))
    uri = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    return Drawn(uri=uri, width_pt=width, height_pt=height, depth_pt=max(height + min_y, 0.0))
