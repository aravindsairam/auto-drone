"""Area-coverage patterns for agriculture and (generic) cleaning.

Driven by *effective swath width* + *overlap* -- the agronomy rule from the
spraying literature: adjacent passes are spaced at ``swath * (1 - overlap)``.

  boustrophedon          back-and-forth lanes over a rectangle (the workhorse)
  circular_*             cover a disk of given radius -- the "agri pattern":
                           - boustrophedon lanes clipped to the circle
                           - concentric rings
                           - archimedean spiral (fewest turns)
  polygon_boustrophedon  parallel-swath lanes over an *arbitrary* field
                         polygon (absolute GPS ring), ag-drone style: lanes
                         follow the longest edge, a headland margin rings the
                         field, turns happen in the headland. Needs shapely
                         (``pip install -e '.[fields]'``).

Each returns ordered waypoints. ``*_local`` forms return metres for testing.
"""

from __future__ import annotations

import math

from autodrone.geo import global_to_local, initial_bearing, local_to_global
from autodrone.patterns.base import (
    Anchor,
    LocalPoint,
    project,
    spacing_from_swath,
    symmetric_offsets,
)
from autodrone.models import Waypoint


def boustrophedon_local(
    length_m: float, width_m: float, swath_width_m: float, overlap: float, alt_m: float
) -> list[LocalPoint]:
    """Serpentine lanes over a ``length_m`` (north) x ``width_m`` (east)
    rectangle centred on the anchor. Lanes run along north, stepped along east."""
    spacing = spacing_from_swath(swath_width_m, overlap)
    lanes_e = symmetric_offsets(width_m, spacing)
    half_l = length_m / 2.0
    pts: list[LocalPoint] = []
    for i, e in enumerate(lanes_e):
        if i % 2 == 0:
            pts.append(LocalPoint(-half_l, e, alt_m))
            pts.append(LocalPoint(+half_l, e, alt_m))
        else:
            pts.append(LocalPoint(+half_l, e, alt_m))
            pts.append(LocalPoint(-half_l, e, alt_m))
    return pts


def circular_boustrophedon_local(
    radius_m: float, swath_width_m: float, overlap: float, alt_m: float
) -> list[LocalPoint]:
    """Boustrophedon lanes clipped to a disk of ``radius_m`` -- the standard
    'cover this circular field' pattern."""
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}")
    spacing = spacing_from_swath(swath_width_m, overlap)
    lanes_e = symmetric_offsets(2 * radius_m, spacing)
    pts: list[LocalPoint] = []
    flip = False
    for e in lanes_e:
        chord = radius_m * radius_m - e * e
        if chord <= 0.0:
            continue  # lane is tangent to / outside the circle
        half_chord = math.sqrt(chord)
        ends = (-half_chord, +half_chord)
        if flip:
            ends = (half_chord, -half_chord)
        pts.append(LocalPoint(ends[0], e, alt_m))
        pts.append(LocalPoint(ends[1], e, alt_m))
        flip = not flip
    return pts


def concentric_local(
    radius_m: float, swath_width_m: float, overlap: float, alt_m: float, n_points: int = 36
) -> list[LocalPoint]:
    """Concentric rings from the outer radius inward, spaced by swath*(1-overlap)."""
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}")
    spacing = spacing_from_swath(swath_width_m, overlap)
    pts: list[LocalPoint] = []
    r = radius_m
    while r > spacing * 0.5:
        for i in range(n_points + 1):
            theta = 2 * math.pi * i / n_points
            pts.append(LocalPoint(r * math.cos(theta), r * math.sin(theta), alt_m))
        r -= spacing
    return pts


def spiral_local(
    radius_m: float, swath_width_m: float, overlap: float, alt_m: float, points_per_turn: int = 36
) -> list[LocalPoint]:
    """Archimedean spiral from centre out to ``radius_m``; radial growth per
    turn = swath*(1-overlap). Fewest turns -> efficient for circular fields."""
    if radius_m <= 0.0:
        raise ValueError(f"radius_m must be > 0, got {radius_m}")
    spacing = spacing_from_swath(swath_width_m, overlap)
    a = spacing / (2 * math.pi)  # r = a * theta
    theta_max = radius_m / a if a > 0 else 0.0
    dtheta = 2 * math.pi / points_per_turn
    pts: list[LocalPoint] = []
    theta = 0.0
    while theta <= theta_max:
        r = a * theta
        pts.append(LocalPoint(r * math.cos(theta), r * math.sin(theta), alt_m))
        theta += dtheta
    return pts


_CIRCULAR_MODES = {
    "boustrophedon": circular_boustrophedon_local,
    "concentric": concentric_local,
    "spiral": spiral_local,
}


def circular_coverage_local(
    radius_m: float, swath_width_m: float, overlap: float, alt_m: float, mode: str = "boustrophedon"
) -> list[LocalPoint]:
    if mode not in _CIRCULAR_MODES:
        raise ValueError(f"mode must be one of {sorted(_CIRCULAR_MODES)}, got {mode!r}")
    return _CIRCULAR_MODES[mode](radius_m, swath_width_m, overlap, alt_m)


# -- public, projected-to-GPS forms -----------------------------------------

def boustrophedon(
    anchor: Anchor, length_m: float, width_m: float, swath_width_m: float, overlap: float, alt_m: float
) -> list[Waypoint]:
    return project(anchor, boustrophedon_local(length_m, width_m, swath_width_m, overlap, alt_m))


def circular_coverage(
    anchor: Anchor, radius_m: float, swath_width_m: float, overlap: float, alt_m: float,
    mode: str = "boustrophedon",
) -> list[Waypoint]:
    return project(anchor, circular_coverage_local(radius_m, swath_width_m, overlap, alt_m, mode))


# -- arbitrary field polygons (agriculture) ----------------------------------

def _validate_ring(polygon: list) -> list[tuple[float, float]]:
    """Normalize a [[lat, lon], ...] ring: numeric, in range, >= 3 distinct
    vertices, closing duplicate dropped. Raises ValueError with a reason."""
    if not isinstance(polygon, (list, tuple)) or len(polygon) < 3:
        raise ValueError("polygon must be a list of at least 3 [lat, lon] vertices")
    ring: list[tuple[float, float]] = []
    for i, v in enumerate(polygon):
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            raise ValueError(f"polygon vertex {i} must be [lat, lon]")
        try:
            lat, lon = float(v[0]), float(v[1])
        except (TypeError, ValueError):
            raise ValueError(f"polygon vertex {i} is not numeric") from None
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError(f"polygon vertex {i} out of lat/lon range: {v}")
        ring.append((lat, lon))
    if ring[0] == ring[-1]:
        ring.pop()
    if len(ring) < 3:
        raise ValueError("polygon must have at least 3 distinct vertices")
    return ring


def _longest_edge_bearing(ring: list[tuple[float, float]]) -> float:
    """Compass bearing (deg) of the polygon's longest edge -- the agronomic
    default lane direction (fewest turns; follows how the field is worked)."""
    best_len, best_bearing = -1.0, 0.0
    for i in range(len(ring)):
        (lat1, lon1), (lat2, lon2) = ring[i], ring[(i + 1) % len(ring)]
        n1, e1 = global_to_local(lat1, lon1, lat2, lon2)
        length = math.hypot(n1, e1)
        if length > best_len:
            best_len = length
            best_bearing = initial_bearing(lat1, lon1, lat2, lon2)
    return best_bearing


def polygon_boustrophedon(
    polygon: list,
    swath_width_m: float,
    overlap: float,
    alt_m: float,
    *,
    angle_deg: float | None = None,
    headland_m: float | None = None,
    speed_m_s: float | None = None,
) -> list[Waypoint]:
    """Parallel-swath coverage of an arbitrary field polygon (ag-drone style).

    ``polygon`` is an absolute-GPS ring ``[[lat, lon], ...]`` -- unlike the
    anchor-centred patterns, this one is fixed to the world. Lanes are spaced
    at ``swath * (1 - overlap)`` (exact -- deposition uniformity depends on
    it), run along ``angle_deg`` (compass; None = longest edge), and stay
    inside a ``headland_m`` inset (None = one swath width) where the turns
    happen. Waypoints are tagged ``coverage`` (application lane) or ``turn``.

    Interior holes are not supported in v1. Concave fields are: a lane that
    crosses a notch is split into separate coverage segments joined by a
    ``turn`` leg.
    """
    try:
        from shapely.affinity import rotate as shp_rotate
        from shapely.geometry import LineString, Polygon
    except ImportError:
        raise ValueError(
            "field coverage needs shapely -- install with: pip install -e '.[fields]'"
        ) from None

    ring = _validate_ring(polygon)
    spacing = spacing_from_swath(swath_width_m, overlap)
    headland = swath_width_m if headland_m is None else float(headland_m)

    # Local ENU frame (x=east, y=north) anchored at the vertex mean.
    anchor_lat = sum(lat for lat, _ in ring) / len(ring)
    anchor_lon = sum(lon for _, lon in ring) / len(ring)
    xy = []
    for lat, lon in ring:
        n, e = global_to_local(anchor_lat, anchor_lon, lat, lon)
        xy.append((e, n))
    poly = Polygon(xy)
    if not poly.is_valid:
        raise ValueError("polygon is self-intersecting or degenerate")

    inset = poly.buffer(-headland)
    if inset.is_empty:
        raise ValueError(
            f"field is too small for a {headland:.1f} m headland margin -- "
            "reduce headland_m or enlarge the field"
        )

    # Rotate so lanes (compass bearing) run along +x. A compass bearing b has
    # ENU direction (sin b, cos b); its angle from +x is atan2(cos b, sin b).
    bearing = _longest_edge_bearing(ring) if angle_deg is None else float(angle_deg)
    beta = math.degrees(math.atan2(math.cos(math.radians(bearing)),
                                   math.sin(math.radians(bearing))))
    inset_rot = shp_rotate(inset, -beta, origin=(0, 0))

    # Exact-spacing scanlines, lane block centred between the inset bounds.
    minx, miny, maxx, maxy = inset_rot.bounds
    height = maxy - miny
    if height <= spacing:
        ys = [(miny + maxy) / 2.0]
    else:
        n_lanes = int(height // spacing) + 1
        margin = (height - (n_lanes - 1) * spacing) / 2.0
        ys = [miny + margin + i * spacing for i in range(n_lanes)]

    def _segments_at(y: float) -> list[tuple[float, float]]:
        cut = inset_rot.intersection(LineString([(minx - 10.0, y), (maxx + 10.0, y)]))
        geoms = getattr(cut, "geoms", [cut])
        segs = []
        for g in geoms:
            if g.geom_type == "LineString" and g.length > 0.01:
                xs = [p[0] for p in g.coords]
                segs.append((min(xs), max(xs)))
        return sorted(segs)

    pts: list[tuple[float, float, str]] = []  # (x, y, tag) in rotated frame
    for i, y in enumerate(ys):
        segs = _segments_at(y)
        if i % 2 == 1:  # serpentine: alternate direction per lane
            segs = [(x1, x0) for x0, x1 in reversed(segs)]
        for x0, x1 in segs:
            pts.append((x0, y, "turn"))      # leg arriving here is a turn/transit
            pts.append((x1, y, "coverage"))  # leg arriving here is a coverage pass
    if not pts:
        raise ValueError("no coverage lanes fit inside the field after the headland inset")

    # Un-rotate, un-project -> absolute GPS.
    cb, sb = math.cos(math.radians(beta)), math.sin(math.radians(beta))
    out: list[Waypoint] = []
    for x, y, tag in pts:
        e, n = x * cb - y * sb, x * sb + y * cb
        lat, lon = local_to_global(anchor_lat, anchor_lon, n, e)
        out.append(Waypoint(lat=lat, lon=lon, alt_m=alt_m, speed_m_s=speed_m_s, tag=tag))
    return out
