"""Text/name pattern: fly a word as a GPS ground track.

A multi-stroke vector font (A-Z, 0-9, space). Each glyph is a list of strokes;
each stroke a polyline in a unit box (x in [0,1] = left->right, y in [0,1] =
baseline->top). Glyphs are laid left-to-right, scaled to ``char_height_m``, and
projected NORTH-UP (heading is ignored) so the name reads correctly on a
north-up map (e.g. QGroundControl's flight track).

The drone flies one continuous path, so straight connector lines appear between
strokes/letters -- unavoidable on a 2D track without a controllable payload, but
the letters stay legible at a reasonable size (>= ~10 m tall).
"""

from __future__ import annotations

from autodrone.models import Waypoint
from autodrone.patterns.base import Anchor, LocalPoint, project

# Unit-box stroke font. Curves are approximated by short segments.
GLYPHS: dict[str, list[list[tuple[float, float]]]] = {
    " ": [],
    "A": [[(0, 0), (0.5, 1), (1, 0)], [(0.2, 0.4), (0.8, 0.4)]],
    "B": [[(0, 0), (0, 1), (0.7, 1), (0.9, 0.85), (0.9, 0.6), (0.7, 0.5), (0, 0.5)],
          [(0.7, 0.5), (0.95, 0.35), (0.95, 0.15), (0.7, 0), (0, 0)]],
    "C": [[(1, 0.85), (0.6, 1), (0.2, 0.85), (0, 0.5), (0.2, 0.15), (0.6, 0), (1, 0.15)]],
    "D": [[(0, 0), (0, 1), (0.55, 1), (0.9, 0.7), (0.9, 0.3), (0.55, 0), (0, 0)]],
    "E": [[(1, 1), (0, 1), (0, 0), (1, 0)], [(0, 0.5), (0.7, 0.5)]],
    "F": [[(1, 1), (0, 1), (0, 0)], [(0, 0.5), (0.7, 0.5)]],
    "G": [[(1, 0.85), (0.6, 1), (0.2, 0.85), (0, 0.5), (0.2, 0.15), (0.6, 0),
           (0.95, 0.15), (0.95, 0.45), (0.6, 0.45)]],
    "H": [[(0, 1), (0, 0)], [(0, 0.5), (1, 0.5)], [(1, 1), (1, 0)]],
    "I": [[(0.2, 1), (0.8, 1)], [(0.5, 1), (0.5, 0)], [(0.2, 0), (0.8, 0)]],
    "J": [[(1, 1), (1, 0.2), (0.8, 0), (0.4, 0), (0.2, 0.2)]],
    "K": [[(0, 1), (0, 0)], [(0, 0.45), (1, 1)], [(0.25, 0.55), (1, 0)]],
    "L": [[(0, 1), (0, 0), (1, 0)]],
    "M": [[(0, 0), (0, 1), (0.5, 0.4), (1, 1), (1, 0)]],
    "N": [[(0, 0), (0, 1), (1, 0), (1, 1)]],
    "O": [[(0.5, 1), (0.15, 0.85), (0, 0.5), (0.15, 0.15), (0.5, 0),
           (0.85, 0.15), (1, 0.5), (0.85, 0.85), (0.5, 1)]],
    "P": [[(0, 0), (0, 1), (0.7, 1), (0.95, 0.8), (0.7, 0.55), (0, 0.55)]],
    "Q": [[(0.5, 1), (0.15, 0.85), (0, 0.5), (0.15, 0.15), (0.5, 0),
           (0.85, 0.15), (1, 0.5), (0.85, 0.85), (0.5, 1)], [(0.6, 0.3), (1, 0)]],
    "R": [[(0, 0), (0, 1), (0.7, 1), (0.95, 0.8), (0.7, 0.55), (0, 0.55)],
          [(0.35, 0.55), (1, 0)]],
    "S": [[(1, 0.85), (0.6, 1), (0.2, 0.9), (0.1, 0.65), (0.45, 0.5), (0.75, 0.42),
           (0.9, 0.25), (0.75, 0.05), (0.35, 0), (0, 0.15)]],
    "T": [[(0, 1), (1, 1)], [(0.5, 1), (0.5, 0)]],
    "U": [[(0, 1), (0, 0.2), (0.2, 0), (0.8, 0), (1, 0.2), (1, 1)]],
    "V": [[(0, 1), (0.5, 0), (1, 1)]],
    "W": [[(0, 1), (0.25, 0), (0.5, 0.6), (0.75, 0), (1, 1)]],
    "X": [[(0, 1), (1, 0)], [(0, 0), (1, 1)]],
    "Y": [[(0, 1), (0.5, 0.5), (1, 1)], [(0.5, 0.5), (0.5, 0)]],
    "Z": [[(0, 1), (1, 1), (0, 0), (1, 0)]],
    "0": [[(0.5, 1), (0.15, 0.85), (0, 0.5), (0.15, 0.15), (0.5, 0),
           (0.85, 0.15), (1, 0.5), (0.85, 0.85), (0.5, 1)], [(0.2, 0.2), (0.8, 0.8)]],
    "1": [[(0.25, 0.8), (0.5, 1), (0.5, 0)], [(0.25, 0), (0.75, 0)]],
    "2": [[(0.1, 0.8), (0.5, 1), (0.9, 0.8), (0.9, 0.6), (0.1, 0.05), (1, 0.05)]],
    "3": [[(0.1, 1), (0.9, 1), (0.5, 0.55), (0.9, 0.3), (0.7, 0), (0.2, 0.05)]],
    "4": [[(0.7, 0), (0.7, 1), (0, 0.35), (1, 0.35)]],
    "5": [[(0.9, 1), (0.2, 1), (0.15, 0.55), (0.6, 0.6), (0.9, 0.4), (0.8, 0.1),
           (0.4, 0), (0.1, 0.15)]],
    "6": [[(0.8, 0.9), (0.4, 1), (0.1, 0.6), (0.1, 0.25), (0.4, 0), (0.8, 0.15),
           (0.85, 0.4), (0.5, 0.55), (0.15, 0.45)]],
    "7": [[(0, 1), (1, 1), (0.4, 0)]],
    "8": [[(0.5, 0.55), (0.2, 0.7), (0.3, 0.95), (0.7, 0.95), (0.8, 0.7), (0.5, 0.55),
           (0.2, 0.35), (0.3, 0.05), (0.7, 0.05), (0.8, 0.35), (0.5, 0.55)]],
    "9": [[(0.2, 0.1), (0.6, 0), (0.9, 0.4), (0.9, 0.75), (0.6, 1), (0.2, 0.85),
           (0.15, 0.6), (0.5, 0.45), (0.9, 0.55)]],
}

MAX_CHARS = 16


def supported_chars() -> set[str]:
    return set(GLYPHS)


def text_local(
    text: str, char_height_m: float, alt_m: float,
    aspect: float = 0.7, spacing_frac: float = 0.3,
) -> list[LocalPoint]:
    """Lay ``text`` out in the local north-up frame (north = up, east = right),
    centred on the origin. Letters A-Z / 0-9 / space; case-insensitive."""
    text = text.upper()
    if not text.strip():
        raise ValueError("text is empty")
    if len(text) > MAX_CHARS:
        raise ValueError(f"text too long (max {MAX_CHARS} chars)")
    unknown = sorted({c for c in text if c not in GLYPHS})
    if unknown:
        raise ValueError(f"unsupported characters: {''.join(unknown)} "
                         f"(supported: A-Z, 0-9, space)")
    if char_height_m <= 0:
        raise ValueError("char_height_m must be > 0")

    h = char_height_m
    gw = h * aspect
    space = h * spacing_frac
    total_w = len(text) * gw + (len(text) - 1) * space
    x0 = -total_w / 2.0

    pts: list[LocalPoint] = []
    cx = x0
    for ch in text:
        for stroke in GLYPHS[ch]:
            for gx, gy in stroke:
                east = cx + gx * gw
                north = gy * h - h / 2.0
                pts.append(LocalPoint(north, east, alt_m))
        cx += gw + space
    return pts


def text(
    anchor: Anchor, text: str, char_height_m: float, alt_m: float, speed_m_s: float = 1.5,
) -> list[Waypoint]:
    """North-up (align_heading=False) so the name reads on a north-up map.

    Waypoints carry a slow per-leg speed so the drone tracks the letter corners
    tightly instead of rounding them; the Safety Kernel still clamps to the
    global max."""
    wps = project(anchor, text_local(text, char_height_m, alt_m), align_heading=False)
    if speed_m_s is None:
        return wps
    return [Waypoint(w.lat, w.lon, w.alt_m, w.heading_deg, speed_m_s) for w in wps]
