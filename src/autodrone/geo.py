"""WGS-84 spherical geometry helpers.

Pure functions, no dependencies. Patterns are computed in a *local tangent
plane* (north/east metres relative to an anchor) where the math is simple and
testable, then projected to global lat/lon with :func:`local_to_global`.

Accuracy is sub-metre for the <1 km extents we operate in.
"""

from __future__ import annotations

import math

# Mean Earth radius (IUGG), metres.
EARTH_RADIUS_M = 6_371_008.8


def normalize_heading(deg: float) -> float:
    """Wrap a compass heading to [0, 360)."""
    return deg % 360.0


def normalize_angle_deg(deg: float) -> float:
    """Wrap a signed angle to [-180, 180). The degree analogue of
    Auterion's ``normalizeAngle`` (which wraps radians to [-pi, pi))."""
    return (deg + 180.0) % 360.0 - 180.0


def heading_error_deg(target_deg: float, current_deg: float) -> float:
    """Smallest absolute difference between two headings, in [0, 180]."""
    return abs(normalize_angle_deg(target_deg - current_deg))


def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two lat/lon points, in metres."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return EARTH_RADIUS_M * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def initial_bearing(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial compass bearing (deg, 0=N, 90=E) from point 1 to point 2."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dlam = math.radians(lon2 - lon1)
    y = math.sin(dlam) * math.cos(phi2)
    x = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dlam)
    return normalize_heading(math.degrees(math.atan2(y, x)))


def destination_point(lat: float, lon: float, bearing_deg: float, distance_m: float) -> tuple[float, float]:
    """Point reached by travelling ``distance_m`` along ``bearing_deg`` from
    (lat, lon). Spherical 'direct geodesic' formula."""
    delta = distance_m / EARTH_RADIUS_M
    theta = math.radians(bearing_deg)
    phi1, lam1 = math.radians(lat), math.radians(lon)
    sin_phi2 = math.sin(phi1) * math.cos(delta) + math.cos(phi1) * math.sin(delta) * math.cos(theta)
    phi2 = math.asin(max(-1.0, min(1.0, sin_phi2)))
    lam2 = lam1 + math.atan2(
        math.sin(theta) * math.sin(delta) * math.cos(phi1),
        math.cos(delta) - math.sin(phi1) * math.sin(phi2),
    )
    # Normalise longitude to [-180, 180).
    lon2 = (math.degrees(lam2) + 540.0) % 360.0 - 180.0
    return math.degrees(phi2), lon2


def local_to_global(
    anchor_lat: float, anchor_lon: float, north_m: float, east_m: float
) -> tuple[float, float]:
    """Project a local north/east offset (metres) from an anchor to lat/lon."""
    distance = math.hypot(north_m, east_m)
    if distance == 0.0:
        return anchor_lat, anchor_lon
    bearing = normalize_heading(math.degrees(math.atan2(east_m, north_m)))
    return destination_point(anchor_lat, anchor_lon, bearing, distance)


def global_to_local(
    anchor_lat: float, anchor_lon: float, lat: float, lon: float
) -> tuple[float, float]:
    """Inverse of :func:`local_to_global`: (lat, lon) -> local (north, east)
    metres from the anchor. Equirectangular; sub-metre for <1 km extents."""
    north = math.radians(lat - anchor_lat) * EARTH_RADIUS_M
    east = math.radians(lon - anchor_lon) * EARTH_RADIUS_M * math.cos(math.radians(anchor_lat))
    return north, east


def ring_area_m2(ring_ne: list[tuple[float, float]]) -> float:
    """Shoelace area of a (north, east) polygon ring, in m^2 (absolute)."""
    n = len(ring_ne)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        y1, x1 = ring_ne[i]
        y2, x2 = ring_ne[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return abs(acc) / 2.0


def rotate_local(north_m: float, east_m: float, rotation_deg: float) -> tuple[float, float]:
    """Rotate a local (north, east) vector clockwise by ``rotation_deg``.

    Used to align patterns with the drone's heading: a pattern authored in a
    north-up frame becomes heading-up by rotating every offset by the heading.
    """
    theta = math.radians(rotation_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    # Clockwise rotation in the north/east (x/y) plane.
    n = north_m * cos_t - east_m * sin_t
    e = north_m * sin_t + east_m * cos_t
    return n, e
