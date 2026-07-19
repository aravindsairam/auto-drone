import math

import pytest

from autodrone import geo

# 1 degree of latitude (or longitude at the equator) in metres, mean radius.
DEG_M = 2 * math.pi * geo.EARTH_RADIUS_M / 360.0  # ~111194.9


def test_haversine_one_degree_equator():
    assert geo.haversine_distance(0, 0, 0, 1) == pytest.approx(DEG_M, rel=1e-6)
    assert geo.haversine_distance(0, 0, 1, 0) == pytest.approx(DEG_M, rel=1e-6)


def test_haversine_zero():
    assert geo.haversine_distance(12.3, 45.6, 12.3, 45.6) == pytest.approx(0.0, abs=1e-9)


def test_destination_north_and_east():
    lat, lon = geo.destination_point(0, 0, 0, 1000)  # due north
    assert lat == pytest.approx(1000 / DEG_M, rel=1e-4)
    assert lon == pytest.approx(0.0, abs=1e-9)

    lat, lon = geo.destination_point(0, 0, 90, 1000)  # due east
    assert lat == pytest.approx(0.0, abs=1e-6)
    assert lon == pytest.approx(1000 / DEG_M, rel=1e-4)


def test_local_to_global_roundtrip():
    lat0, lon0 = 47.3977, 8.5456  # Zurich-ish
    lat, lon = geo.local_to_global(lat0, lon0, north_m=120, east_m=-80)
    # Distance back to anchor should equal the offset magnitude.
    d = geo.haversine_distance(lat0, lon0, lat, lon)
    assert d == pytest.approx(math.hypot(120, 80), rel=1e-3)


def test_normalize_angle_deg():
    assert geo.normalize_angle_deg(190) == pytest.approx(-170)
    assert geo.normalize_angle_deg(-190) == pytest.approx(170)
    assert geo.normalize_angle_deg(45) == pytest.approx(45)


def test_heading_error_wraps():
    assert geo.heading_error_deg(350, 10) == pytest.approx(20)
    assert geo.heading_error_deg(10, 350) == pytest.approx(20)
    assert geo.heading_error_deg(0, 180) == pytest.approx(180)


def test_rotate_local_90_clockwise():
    # North vector rotated 90 deg clockwise -> points east.
    n, e = geo.rotate_local(1.0, 0.0, 90)
    assert n == pytest.approx(0.0, abs=1e-9)
    assert e == pytest.approx(1.0, abs=1e-9)
