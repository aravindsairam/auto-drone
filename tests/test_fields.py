"""Field-coverage module tests (lean: geometry invariants, safety-critical
rejections, one web happy path). No network, no parquet download -- the
public-data path uses a tiny in-test parquet fixture."""

import dataclasses
import math
import time

import pytest

shapely = pytest.importorskip("shapely")

from autodrone.fields.store import FieldStore, ring_area_ha  # noqa: E402
from autodrone.geo import global_to_local, haversine_distance  # noqa: E402
from autodrone.patterns.coverage import polygon_boustrophedon  # noqa: E402

HOME_LAT, HOME_LON = 47.3977, 8.5456
R = 6_371_008.8


def offset(lat, lon, north_m, east_m):
    return (lat + math.degrees(north_m / R),
            lon + math.degrees(east_m / (R * math.cos(math.radians(lat)))))


def rect_ring(north_m, east_m, *, center=(HOME_LAT, HOME_LON), rotate_deg=0.0):
    """Rectangle ring [[lat, lon], ...] centred on ``center``."""
    corners = [(-north_m / 2, -east_m / 2), (-north_m / 2, east_m / 2),
               (north_m / 2, east_m / 2), (north_m / 2, -east_m / 2)]
    t = math.radians(rotate_deg)
    ring = []
    for n, e in corners:
        nr = n * math.cos(t) - e * math.sin(t)
        er = n * math.sin(t) + e * math.cos(t)
        ring.append(list(offset(center[0], center[1], nr, er)))
    return ring


# -- geometry invariants -------------------------------------------------------


def test_lane_spacing_is_exact_effective_swath():
    """Deposition uniformity depends on exact swath*(1-overlap) spacing."""
    wps = polygon_boustrophedon(rect_ring(50, 80), 7.0, 0.1, alt_m=10.0)
    norths = sorted({round(global_to_local(HOME_LAT, HOME_LON, w.lat, w.lon)[0], 3)
                     for w in wps})
    diffs = {round(b - a, 3) for a, b in zip(norths, norths[1:])}
    assert diffs == {round(7.0 * 0.9, 3)}


def test_lanes_stay_inside_headland_inset():
    from shapely.geometry import Point, Polygon
    ring = rect_ring(60, 90)
    wps = polygon_boustrophedon(ring, 7.0, 0.0, alt_m=10.0, headland_m=8.0)
    poly = Polygon([(global_to_local(HOME_LAT, HOME_LON, la, lo)[1],
                     global_to_local(HOME_LAT, HOME_LON, la, lo)[0])
                    for la, lo in ring])
    inset = poly.buffer(-8.0 + 0.05)  # tolerance for projection round-trip
    for w in wps:
        n, e = global_to_local(HOME_LAT, HOME_LON, w.lat, w.lon)
        assert inset.contains(Point(e, n)), f"waypoint outside inset: {(n, e)}"


def test_auto_angle_follows_longest_edge():
    """Rectangle rotated 30 deg: lanes must run along the rotated long axis."""
    wps = polygon_boustrophedon(rect_ring(40, 120, rotate_deg=30.0), 6.0, 0.0,
                                alt_m=10.0)
    lanes = [(a, b) for a, b in zip(wps, wps[1:]) if b.tag == "coverage"]
    assert lanes
    for a, b in lanes:
        n1, e1 = global_to_local(HOME_LAT, HOME_LON, a.lat, a.lon)
        n2, e2 = global_to_local(HOME_LAT, HOME_LON, b.lat, b.lon)
        bearing = math.degrees(math.atan2(e2 - e1, n2 - n1)) % 180.0
        # long (east) axis rotated +30 deg clockwise from north-frame east
        assert abs(bearing - 120.0) < 1.5


def test_concave_field_splits_lanes_and_stays_inside():
    from collections import Counter

    from shapely.geometry import Point, Polygon

    # U-shape: lanes along the 100 m base; the notch splits upper scanlines.
    u_shape = [(0, 0), (0, 100), (60, 100), (60, 70), (20, 70), (20, 30),
               (60, 30), (60, 0)]
    ring = [list(offset(HOME_LAT, HOME_LON, n, e)) for n, e in u_shape]
    wps = polygon_boustrophedon(ring, 6.0, 0.0, alt_m=10.0, headland_m=5.0,
                                angle_deg=90.0)
    poly = Polygon([(e, n) for n, e in u_shape])
    for w in wps:
        n, e = global_to_local(HOME_LAT, HOME_LON, w.lat, w.lon)
        assert poly.buffer(-5.0 + 0.05).contains(Point(e, n))
    # lanes crossing the notch produce two segments -> 4 waypoints at that north
    per_lane = Counter(round(global_to_local(HOME_LAT, HOME_LON, w.lat, w.lon)[0], 1)
                       for w in wps)
    assert max(per_lane.values()) >= 4


def test_degenerate_polygons_rejected():
    with pytest.raises(ValueError, match="at least 3"):
        polygon_boustrophedon([[HOME_LAT, HOME_LON], [HOME_LAT + 1e-4, HOME_LON]],
                              7.0, 0.0, 10.0)
    with pytest.raises(ValueError, match="headland"):
        polygon_boustrophedon(rect_ring(8, 8), 7.0, 0.0, 10.0)  # 8 m field, 7 m margin
    bow_tie = [[0, 0], [1e-3, 1e-3], [0, 1e-3], [1e-3, 0]]
    with pytest.raises(ValueError, match="self-intersecting"):
        polygon_boustrophedon(bow_tie, 7.0, 0.0, 10.0)


def test_waypoints_carry_speed_and_tags():
    wps = polygon_boustrophedon(rect_ring(50, 80), 7.0, 0.0, alt_m=12.0,
                                speed_m_s=5.5)
    assert all(w.speed_m_s == 5.5 and w.alt_m == 12.0 for w in wps)
    assert {w.tag for w in wps} == {"turn", "coverage"}


# -- FieldStore ----------------------------------------------------------------


def test_store_save_lookup_and_shadowing(tmp_path):
    store = FieldStore(tmp_path / "fields.db")
    big = store.save("big", rect_ring(200, 200))
    small = store.save("small", rect_ring(50, 50))
    hit = store.lookup(HOME_LAT, HOME_LON)
    assert hit is not None and hit.id == small.id  # smallest containing wins
    far = offset(HOME_LAT, HOME_LON, 5000, 0)
    assert store.lookup(*far) is None
    assert {f.id for f in store.list()} == {big.id, small.id}
    assert store.get(small.id).area_ha == pytest.approx(0.25, rel=0.01)


def test_store_editing_public_field_creates_shadow_copy(tmp_path):
    store = FieldStore(tmp_path / "fields.db")
    with pytest.raises(KeyError):
        store.update("nonexistent", polygon=rect_ring(10, 10))
    copy = store.update("pub:abc123", name="mine", polygon=rect_ring(40, 40))
    assert copy.source == "ftw-edited" and not copy.id.startswith("pub:")
    assert store.lookup(HOME_LAT, HOME_LON).id == copy.id


def test_store_public_parquet_lookup(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from shapely import to_wkb
    from shapely.geometry import Polygon

    ring = rect_ring(80, 80)
    geom = Polygon([(lo, la) for la, lo in ring])  # x=lon, y=lat
    table = pa.table({"id": pa.array(["parcel-1"]),
                      "area": pa.array([0.64], pa.float64()),
                      "geometry": pa.array([to_wkb(geom)], pa.binary())})
    pq.write_table(table, tmp_path / "test.parquet")

    store = FieldStore(tmp_path / "fields.db", parquet_dir=tmp_path)
    hit = store.lookup(HOME_LAT, HOME_LON)
    assert hit is not None and hit.id == "pub:parcel-1" and hit.source == "ftw"
    assert hit.area_ha == 0.64
    # user copy shadows the public parcel
    mine = store.update(hit.id, name="edited", polygon=rect_ring(60, 60))
    assert store.lookup(HOME_LAT, HOME_LON).id == mine.id


def test_ring_area_ha():
    assert ring_area_ha(rect_ring(100, 100)) == pytest.approx(1.0, rel=0.01)


# -- web integration (safety-critical + happy path) ------------------------------

fastapi = pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from autodrone.backends.sim_backend import SimBackend  # noqa: E402
from autodrone.planner.llm import ScriptedClient  # noqa: E402
from autodrone.safety.limits import SafetyLimits  # noqa: E402
from autodrone.web.app import create_app  # noqa: E402


def make_client(tmp_path, **limit_overrides) -> TestClient:
    limits = dataclasses.replace(SafetyLimits.from_yaml(), **limit_overrides)
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=200.0)
    store = FieldStore(tmp_path / "fields.db")
    app = create_app(backend=backend, limits=limits, llm=ScriptedClient([]),
                     control_hz=50.0, connect_backend=True, field_store=store)
    return TestClient(app)


def wait_mission_done(client: TestClient, timeout_s: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        mission = client.get("/api/mission").json()
        if not mission["running"] and mission["plan"] is not None:
            return mission
        time.sleep(0.1)
    raise AssertionError("mission did not finish in time")


def test_field_lookup_miss_404(tmp_path):
    with make_client(tmp_path) as client:
        r = client.get("/api/fields/lookup", params={"lat": HOME_LAT, "lon": HOME_LON})
        assert r.status_code == 404


def test_field_outside_geofence_rejected_at_plan_time(tmp_path):
    with make_client(tmp_path) as client:
        far = offset(HOME_LAT, HOME_LON, 0, 400)  # 400 m out, geofence is 100 m
        ring = rect_ring(60, 60, center=far)
        fid = client.post("/api/fields", json={"name": "far", "polygon": ring}).json()["id"]
        r = client.post(f"/api/fields/{fid}/plan", json={})
        body = r.json()
        assert r.status_code == 200 and body["ok"] is False
        assert any("geofence" in e or "radius" in e for e in body["errors"])


def test_field_draw_plan_execute_happy_path(tmp_path):
    with make_client(tmp_path) as client:
        ring = rect_ring(60, 60)
        saved = client.post("/api/fields", json={"name": "home paddock",
                                                 "polygon": ring}).json()
        assert saved["source"] == "user"
        # lookup now finds the drawn field
        r = client.get("/api/fields/lookup", params={"lat": HOME_LAT, "lon": HOME_LON})
        assert r.status_code == 200 and r.json()["id"] == saved["id"]

        r = client.post(f"/api/fields/{saved['id']}/plan",
                        json={"swath_width_m": 7.0, "overlap": 0.1,
                              "speed_m_s": 5.0, "alt_m": 10.0})
        body = r.json()
        assert body["ok"], body.get("errors")
        plan = body["plan"]
        # no trailing rtl/land: the drone holds at the finishing point
        assert [s["action"] for s in plan["steps"]] == ["takeoff", "pattern"]
        assert body["stats"]["lanes"] >= 5
        assert any(w["tag"] == "coverage" for w in plan["waypoints"])

        # re-planning the same field prunes the superseded draft
        r2 = client.post(f"/api/fields/{saved['id']}/plan", json={"swath_width_m": 9.0})
        plan2 = r2.json()["plan"]
        assert plan2["plan_id"] != plan["plan_id"]
        r = client.post(f"/api/execute/{plan['plan_id']}")
        assert r.status_code == 404  # old draft is gone

        r = client.post(f"/api/execute/{plan2['plan_id']}")
        assert r.status_code == 200
        mission = wait_mission_done(client)
        assert mission["plan"]["status"] == "completed"

        # mission over: the drone HOLDS at the finishing point, still airborne
        state = client.get("/api/state").json()
        last = plan2["waypoints"][-1]
        assert state["armed"] and state["alt_m"] > 5.0
        assert haversine_distance(state["lat"], state["lon"],
                                  last["lat"], last["lon"]) < 2.0

        # operator RTH button brings it home and lands it
        r = client.post("/api/rtl")
        assert r.status_code == 200
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            state = client.get("/api/state").json()
            if not state["armed"]:
                break
            time.sleep(0.1)
        assert not state["armed"]
        assert haversine_distance(state["lat"], state["lon"], HOME_LAT, HOME_LON) < 2.0
