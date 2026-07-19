"""Pattern primitives shared by geometric outlines and coverage paths.

A generator works in a local, north-up frame and returns a list of
:class:`LocalPoint` (north/east metres + altitude). :func:`project` then rotates
the whole pattern to the anchor's heading (so "fly a square" aligns with where
the drone is pointing) and converts to absolute GPS :class:`Waypoint`s.

Absolute-GPS expansion (rather than relative moves) is deliberate: it prevents
heading/position error from accumulating across a long pattern.
"""

from __future__ import annotations

from dataclasses import dataclass

from autodrone.geo import local_to_global, normalize_heading, rotate_local
from autodrone.models import Waypoint


@dataclass(frozen=True)
class LocalPoint:
    """A point in the local north-up tangent frame (metres), plus target AGL."""

    north_m: float
    east_m: float
    alt_m: float
    heading_deg: float | None = None


@dataclass(frozen=True)
class Anchor:
    """Where/how a pattern is placed in the world."""

    lat: float
    lon: float
    alt_m: float
    heading_deg: float = 0.0


def project(anchor: Anchor, points: list[LocalPoint], align_heading: bool = True) -> list[Waypoint]:
    """Convert local pattern points to absolute GPS waypoints.

    If ``align_heading`` the pattern is rotated by the anchor heading so it is
    laid out relative to the drone's facing; otherwise it stays north-up.
    """
    out: list[Waypoint] = []
    rot = anchor.heading_deg if align_heading else 0.0
    for p in points:
        n, e = rotate_local(p.north_m, p.east_m, rot) if rot else (p.north_m, p.east_m)
        lat, lon = local_to_global(anchor.lat, anchor.lon, n, e)
        heading = None
        if p.heading_deg is not None:
            heading = normalize_heading(p.heading_deg + rot)
        out.append(Waypoint(lat=lat, lon=lon, alt_m=p.alt_m, heading_deg=heading))
    return out


def spacing_from_swath(swath_width_m: float, overlap: float) -> float:
    """Lane spacing for coverage = effective swath width minus overlap.

    ``overlap`` is a fraction in [0, 1). This is the agronomy rule from the
    spraying literature: adjacent passes are spaced at swath * (1 - overlap).
    """
    if not 0.0 <= overlap < 1.0:
        raise ValueError(f"overlap must be in [0, 1), got {overlap}")
    if swath_width_m <= 0.0:
        raise ValueError(f"swath_width_m must be > 0, got {swath_width_m}")
    return swath_width_m * (1.0 - overlap)


def symmetric_offsets(extent_m: float, spacing_m: float) -> list[float]:
    """Lane centre-offsets covering [-extent/2, +extent/2], spaced ``spacing_m``,
    symmetric about 0, with both edges included."""
    if spacing_m <= 0.0:
        raise ValueError(f"spacing_m must be > 0, got {spacing_m}")
    half = extent_m / 2.0
    if half <= 0.0:
        return [0.0]
    n = int(half // spacing_m)
    offsets = [i * spacing_m for i in range(-n, n + 1)]
    # Ensure the outer edges are covered even when extent isn't a multiple.
    if offsets[0] > -half:
        offsets.insert(0, -half)
    if offsets[-1] < half:
        offsets.append(half)
    return offsets
