"""Web dashboard tests: safety-critical paths + one happy path (lean by design).

Uses the SimBackend and a ScriptedClient so no Ollama/ROS is needed. TestClient
runs the app (and its background loops) on a real event loop in a worker thread,
so missions execute while the test polls the REST API.
"""

import dataclasses
import time

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from autodrone.backends.sim_backend import SimBackend  # noqa: E402
from autodrone.planner.llm import ScriptedClient  # noqa: E402
from autodrone.safety.limits import SafetyLimits  # noqa: E402
from autodrone.web.app import create_app  # noqa: E402

HOME_LAT, HOME_LON = 47.3977, 8.5456

TAKEOFF_LAND = '[{"action":"takeoff","params":{"alt_m":5.0},"description":"climb"},' \
               '{"action":"land","params":{},"description":"land"}]'
TAKEOFF_HOVER = '[{"action":"takeoff","params":{"alt_m":5.0},"description":"climb"},' \
                '{"action":"hover","params":{"duration_s":30.0},"description":"wait"}]'


def make_client(replies: list[str], **limit_overrides) -> TestClient:
    limits = dataclasses.replace(SafetyLimits.from_yaml(), **limit_overrides)
    backend = SimBackend(HOME_LAT, HOME_LON, time_scale=200.0)
    app = create_app(backend=backend, limits=limits, llm=ScriptedClient(replies),
                     control_hz=50.0, connect_backend=True)
    return TestClient(app)


def wait_mission_done(client: TestClient, timeout_s: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        mission = client.get("/api/mission").json()
        if not mission["running"] and mission["plan"] is not None:
            return mission
        time.sleep(0.1)
    raise AssertionError("mission did not finish in time")


def test_plan_execute_happy_path():
    with make_client([TAKEOFF_LAND]) as client:
        r = client.post("/api/plan", json={"prompt": "take off to 5 m then land"})
        body = r.json()
        assert r.status_code == 200 and body["ok"]
        plan = body["plan"]
        assert len(plan["waypoints"]) > 0            # commanded-path preview data
        assert plan["steps"][0]["wp_count"] == 1     # takeoff -> 1 waypoint

        r = client.post(f"/api/execute/{plan['plan_id']}")
        assert r.status_code == 200

        mission = wait_mission_done(client)
        assert mission["plan"]["status"] == "completed"
        assert any(e["event"] == "plan_done" for e in mission["events"])
        state = client.get("/api/state").json()
        assert state["alt_m"] == pytest.approx(0.0, abs=0.2)  # landed


def test_execute_unknown_plan_is_404():
    with make_client([]) as client:
        assert client.post("/api/execute/nope").status_code == 404


def test_kill_trips_switch_and_blocks_execution():
    with make_client([TAKEOFF_LAND]) as client:
        r = client.post("/api/kill")
        assert r.json()["ok"]
        assert client.get("/api/mission").json()["killswitch_tripped"]

        plan = client.post("/api/plan", json={"prompt": "take off"}).json()["plan"]
        r = client.post(f"/api/execute/{plan['plan_id']}")
        assert r.status_code == 409
        assert "kill-switch" in r.json()["detail"]

        # ground reset re-arms (drone is disarmed on the ground)
        assert client.post("/api/kill/reset").status_code == 200
        assert not client.get("/api/mission").json()["killswitch_tripped"]


def test_deadman_aborts_with_hold_when_no_clients():
    # No WS client ever connects -> deadman must abort the hover mid-step
    # with the configured on_client_loss failsafe.
    with make_client([TAKEOFF_HOVER], client_loss_timeout_s=0.5,
                     on_client_loss="hold") as client:
        plan = client.post("/api/plan", json={"prompt": "hover a while"}).json()["plan"]
        assert client.post(f"/api/execute/{plan['plan_id']}").status_code == 200

        mission = wait_mission_done(client)
        assert mission["plan"]["status"] == "aborted"
        abort = next(e for e in mission["events"] if e["event"] == "abort")
        assert "deadman" in abort["reason"]
        assert abort["failsafe"] == "hold"


def test_takeoff_button_flies_then_land_button_grounds():
    """Topbar TAKEOFF runs as a gated one-step mission (preflight + kernel);
    LAND brings the holding drone back down."""
    with make_client([]) as client:
        r = client.post("/api/takeoff", json={"alt_m": 5.0})
        assert r.status_code == 200

        deadline = time.monotonic() + 15.0
        state = {}
        while time.monotonic() < deadline:
            state = client.get("/api/state").json()
            mission = client.get("/api/mission").json()
            if not mission["running"] and state["armed"]:
                break
            time.sleep(0.1)
        assert state["armed"] and abs(state["alt_m"] - 5.0) < 1.0  # holding at alt

        assert client.post("/api/land").status_code == 200
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            state = client.get("/api/state").json()
            if not state["armed"]:
                break
            time.sleep(0.1)
        assert not state["armed"] and state["alt_m"] < 0.2


def test_takeoff_refused_when_killswitch_tripped():
    with make_client([]) as client:
        client.post("/api/kill")
        r = client.post("/api/takeoff", json={})
        assert r.status_code == 409
