"""Geometric outline patterns: circle, square, rectangle, regular polygon.

These trace the *perimeter* of a shape centred on the anchor (the drone's
current position by default). For area *coverage* see ``coverage.py``.

All return closed loops (last waypoint == first) so the drone ends where it
started. Each function exposes a ``*_local`` form returning metres for testing.
"""

from __future__ import annotations

import math

from autodrone.patterns.base import Anchor, LocalPoint, project
from autodrone.models import Waypoint


def circle_local(radius_m: float, alt_m: float, n_points: int = 36) -> list[LocalPoint]:
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}")
    if n_points < 8:
        raise ValueError(f"n_points must be >= 8, got {n_points}")
    pts = []
    for i in range(n_points + 1):  # +1 closes the loop
        theta = 2 * math.pi * i / n_points
        pts.append(LocalPoint(radius_m * math.cos(theta), radius_m * math.sin(theta), alt_m))
    return pts


def polygon_local(radius_m: float, sides: int, alt_m: float) -> list[LocalPoint]:
    """Regular polygon with ``sides`` vertices on a circumscribed circle."""
    if sides < 3:
        raise ValueError(f"sides must be >= 3, got {sides}")
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}")
    pts = []
    for i in range(sides + 1):  # +1 closes the loop
        theta = 2 * math.pi * i / sides
        pts.append(LocalPoint(radius_m * math.cos(theta), radius_m * math.sin(theta), alt_m))
    return pts


def square_local(side_m: float, alt_m: float) -> list[LocalPoint]:
    if side_m <= 0.0:
        raise ValueError(f"side_m must be > 0, got {side_m}")
    return rectangle_local(side_m, side_m, alt_m)


def rectangle_local(length_m: float, width_m: float, alt_m: float) -> list[LocalPoint]:
    """Rectangle centred on the anchor: ``length_m`` along north, ``width_m``
    along east. Closed loop of 5 points."""
    if length_m <= 0.0 or width_m <= 0.0:
        raise ValueError(f"length/width must be > 0, got {length_m}, {width_m}")
    hl, hw = length_m / 2.0, width_m / 2.0
    corners = [(+hl, -hw), (+hl, +hw), (-hl, +hw), (-hl, -hw), (+hl, -hw)]
    return [LocalPoint(n, e, alt_m) for n, e in corners]


# -- public, projected-to-GPS forms -----------------------------------------

def circle(anchor: Anchor, radius_m: float, alt_m: float, n_points: int = 36) -> list[Waypoint]:
    return project(anchor, circle_local(radius_m, alt_m, n_points))


def polygon(anchor: Anchor, radius_m: float, sides: int, alt_m: float) -> list[Waypoint]:
    return project(anchor, polygon_local(radius_m, sides, alt_m))


def square(anchor: Anchor, side_m: float, alt_m: float) -> list[Waypoint]:
    return project(anchor, square_local(side_m, alt_m))


def rectangle(anchor: Anchor, length_m: float, width_m: float, alt_m: float) -> list[Waypoint]:
    return project(anchor, rectangle_local(length_m, width_m, alt_m))
