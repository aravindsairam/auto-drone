import pytest

from autodrone.models import DroneState, MissionPlan, Waypoint
from autodrone.patterns.base import Anchor
from autodrone.patterns import registry
from autodrone.safety.geofence import Cylinder
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.killswitch import SoftwareKillSwitch
from autodrone.safety.limits import SafetyLimits

HOME_LAT, HOME_LON = 47.3977, 8.5456


def good_state(**kw) -> DroneState:
    base = dict(
        lat=HOME_LAT, lon=HOME_LON, alt_m=10.0, heading_deg=0.0, speed_m_s=0.0,
        armed=True, mode="OFFBOARD", battery_pct=90.0, gps_ok=True, ekf_ok=True,
        home_lat=HOME_LAT, home_lon=HOME_LON, home_set=True,
    )
    base.update(kw)
    return DroneState(**base)


@pytest.fixture
def limits() -> SafetyLimits:
    return SafetyLimits.from_yaml()  # loads the real configs/safety.yaml


@pytest.fixture
def kernel(limits) -> SafetyKernel:
    return SafetyKernel(limits)


@pytest.fixture
def armed_ks() -> SoftwareKillSwitch:
    ks = SoftwareKillSwitch()
    ks.arm()
    return ks


# -- config loads -----------------------------------------------------------

def test_real_safety_yaml_loads_and_validates(limits):
    assert limits.max_radius_from_home_m > 0
    assert limits.max_altitude_m > limits.min_altitude_m
    limits.validate()  # does not raise


# -- geofence ---------------------------------------------------------------

def test_cylinder_contains_and_violation():
    cyl = Cylinder(HOME_LAT, HOME_LON, max_radius_m=100, min_alt_m=1, max_alt_m=30)
    assert cyl.contains(HOME_LAT, HOME_LON, 10)
    far = Waypoint(HOME_LAT + 0.01, HOME_LON, 10)  # ~1.1 km north
    assert cyl.violation(far) is not None
    high = Waypoint(HOME_LAT, HOME_LON, 999)
    assert "ceiling" in cyl.violation(high)
    low = Waypoint(HOME_LAT, HOME_LON, 0.1)
    assert "floor" in cyl.violation(low)


# -- preflight --------------------------------------------------------------

def test_preflight_passes_when_healthy(kernel, armed_ks):
    assert kernel.preflight(good_state(), armed_ks).ok


def test_preflight_low_battery(kernel, armed_ks):
    r = kernel.preflight(good_state(battery_pct=5), armed_ks)
    assert not r.ok and any("battery" in x for x in r.reasons)


def test_preflight_no_gps(kernel, armed_ks):
    r = kernel.preflight(good_state(gps_ok=False), armed_ks)
    assert not r.ok and any("GPS" in x for x in r.reasons)


def test_preflight_killswitch_not_armed(kernel):
    r = kernel.preflight(good_state(), SoftwareKillSwitch())  # not armed
    assert not r.ok and any("kill-switch" in x for x in r.reasons)


def test_preflight_killswitch_tripped(kernel, armed_ks):
    armed_ks.trip("operator stop")
    r = kernel.preflight(good_state(), armed_ks)
    assert not r.ok and any("tripped" in x for x in r.reasons)


# -- plan validation --------------------------------------------------------

def test_check_waypoints_inside_geofence(kernel):
    anchor = Anchor(HOME_LAT, HOME_LON, alt_m=10, heading_deg=0)
    wps = registry.expand("circle", {"radius_m": 15, "alt_m": 10}, anchor)
    assert kernel.check_waypoints(wps, good_state()).ok


def test_check_waypoints_outside_geofence_rejected(kernel):
    anchor = Anchor(HOME_LAT, HOME_LON, alt_m=10, heading_deg=0)
    # radius 150 m pattern exceeds the 100 m geofence -> must be rejected.
    wps = registry.expand("circle", {"radius_m": 150, "alt_m": 10}, anchor)
    r = kernel.check_waypoints(wps, good_state())
    assert not r.ok and any("radius" in x for x in r.reasons)


def test_check_waypoints_altitude_ceiling(kernel):
    wp = Waypoint(HOME_LAT, HOME_LON, alt_m=200)
    r = kernel.check_waypoints([wp], good_state())
    assert not r.ok


def test_empty_plan_rejected(kernel):
    assert not kernel.check_waypoints([], good_state()).ok


def test_validate_plan_uses_expanded(kernel):
    plan = MissionPlan(original_prompt="x")
    plan.expanded_waypoints = [Waypoint(HOME_LAT, HOME_LON, 10)]
    assert kernel.validate_plan(plan, good_state()).ok


# -- run-time gates ---------------------------------------------------------

def test_converged_all_within_threshold(kernel):
    tgt = Waypoint(HOME_LAT, HOME_LON, 10.0, heading_deg=0.0)
    assert kernel.converged(good_state(speed_m_s=0.1), tgt)


def test_not_converged_when_moving(kernel):
    tgt = Waypoint(HOME_LAT, HOME_LON, 10.0, heading_deg=0.0)
    assert not kernel.converged(good_state(speed_m_s=2.0), tgt)


def test_not_converged_when_position_off(kernel):
    tgt = Waypoint(HOME_LAT + 0.001, HOME_LON, 10.0)  # ~111 m away
    assert not kernel.converged(good_state(speed_m_s=0.0), tgt)


def test_heading_none_ignored(kernel):
    tgt = Waypoint(HOME_LAT, HOME_LON, 10.0, heading_deg=None)
    assert kernel.is_heading_within_threshold(good_state(heading_deg=123), tgt)


def test_speed_clamping(kernel):
    assert kernel.clamp_horizontal_speed(999) == kernel.limits.max_horizontal_speed_m_s
    assert kernel.clamp_horizontal_speed(0.5) == 0.5
    assert kernel.clamp_horizontal_speed(None) == kernel.limits.max_horizontal_speed_m_s
