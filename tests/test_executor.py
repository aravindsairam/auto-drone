"""Executor integration tests against the in-process SimBackend.

These exercise the run-time gates (wait-for-convergence, mid-step abort,
failsafe) without ROS or PX4. time_scale speeds the sim so tests stay fast.
"""

import asyncio

import pytest

from autodrone.backends.sim_backend import SimBackend
from autodrone.executor import MissionExecutor
from autodrone.geo import haversine_distance
from autodrone.models import DroneState, MissionPlan, MissionStep, PlanStatus
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.killswitch import SoftwareKillSwitch
from autodrone.safety.limits import SafetyLimits

HOME_LAT, HOME_LON = 47.3977, 8.5456


def ground_state() -> DroneState:
    return DroneState(
        lat=HOME_LAT, lon=HOME_LON, alt_m=0.0, heading_deg=0.0, speed_m_s=0.0,
        armed=False, mode="HOLD", battery_pct=95.0, gps_ok=True, ekf_ok=True,
        home_lat=HOME_LAT, home_lon=HOME_LON, home_set=True,
    )


def make_plan(steps) -> MissionPlan:
    plan = MissionPlan(original_prompt="test")
    plan.steps = [MissionStep(action=a, params=p) for a, p in steps]
    plan.status = PlanStatus.APPROVED
    return plan


def kernel() -> SafetyKernel:
    return SafetyKernel(SafetyLimits.from_yaml())


def armed_ks() -> SoftwareKillSwitch:
    ks = SoftwareKillSwitch()
    ks.arm()
    return ks


async def test_executes_takeoff_move_land():
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=80.0)
    events = []
    ex = MissionExecutor(backend, kernel(), armed_ks(), control_hz=50,
                         progress=lambda e: events.append(e["event"]))
    plan = make_plan([
        ("takeoff", {"alt_m": 10.0}),
        ("move", {"direction": "forward", "distance_m": 10.0}),
        ("land", {}),
    ])
    result = await asyncio.wait_for(ex.execute(plan, ground_state()), timeout=20)

    assert result.status == PlanStatus.COMPLETED
    final = await backend.get_state()
    assert final.alt_m == pytest.approx(0.0, abs=0.1)   # landed
    assert not final.armed                               # disarmed
    moved = haversine_distance(HOME_LAT, HOME_LON, final.lat, final.lon)
    assert moved == pytest.approx(10.0, abs=1.0)         # ~10 m north
    assert "plan_done" in events


async def test_runs_circle_pattern():
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=120.0)
    ex = MissionExecutor(backend, kernel(), armed_ks(), control_hz=50)
    plan = make_plan([
        ("takeoff", {"alt_m": 8.0}),
        ("pattern", {"shape": "circle", "radius_m": 10.0, "alt_m": 8.0, "n_points": 12}),
        ("rtl", {}),
    ])
    result = await asyncio.wait_for(ex.execute(plan, ground_state()), timeout=30)
    assert result.status == PlanStatus.COMPLETED
    final = await backend.get_state()
    # RTL returns home.
    assert haversine_distance(HOME_LAT, HOME_LON, final.lat, final.lon) == pytest.approx(0, abs=1.0)


async def test_mid_step_abort_triggers_failsafe():
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=50.0)
    ex = MissionExecutor(backend, kernel(), armed_ks(), control_hz=50)
    plan = make_plan([
        ("takeoff", {"alt_m": 5.0}),
        ("hover", {"duration_s": 30.0}),   # long enough to abort mid-step
        ("land", {}),
    ])
    task = asyncio.create_task(ex.execute(plan, ground_state()))
    await asyncio.sleep(0.4)               # let it take off and start hovering
    ex.request_abort("operator stop")
    result = await asyncio.wait_for(task, timeout=20)

    assert result.status == PlanStatus.ABORTED
    assert result.rejection_reason == "operator stop"   # soft-abort reason propagates
    final = await backend.get_state()
    assert final.alt_m == pytest.approx(0.0, abs=0.1)   # failsafe landed


async def test_refuses_unapproved_plan():
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=50.0)
    ex = MissionExecutor(backend, kernel(), armed_ks())
    plan = make_plan([("takeoff", {"alt_m": 5.0})])
    plan.status = PlanStatus.DRAFT  # not approved
    with pytest.raises(ValueError):
        await ex.execute(plan, ground_state())


async def test_preflight_blocks_execution_on_low_battery():
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=50.0)
    ex = MissionExecutor(backend, kernel(), armed_ks())
    plan = make_plan([("takeoff", {"alt_m": 5.0}), ("land", {})])
    bad = ground_state()
    bad.battery_pct = 5.0
    result = await ex.execute(plan, bad)
    assert result.status == PlanStatus.REJECTED
    assert "battery" in (result.rejection_reason or "")
