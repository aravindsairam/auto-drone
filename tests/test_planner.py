import pytest

from autodrone.models import DroneState, PlanStatus
from autodrone.planner.llm import ScriptedClient
from autodrone.planner.planner import MissionPlanner
from autodrone.planner.validator import extract_json_array, parse_plan
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.limits import SafetyLimits

HOME_LAT, HOME_LON = 47.3977, 8.5456


def state() -> DroneState:
    return DroneState(
        lat=HOME_LAT, lon=HOME_LON, alt_m=0.0, heading_deg=0.0, speed_m_s=0.0,
        armed=False, mode="HOLD", battery_pct=95.0, gps_ok=True, ekf_ok=True,
        home_lat=HOME_LAT, home_lon=HOME_LON, home_set=True,
    )


@pytest.fixture
def kernel() -> SafetyKernel:
    return SafetyKernel(SafetyLimits.from_yaml())


VALID = (
    '[{"action":"takeoff","params":{"alt_m":10}},'
    '{"action":"pattern","params":{"shape":"circle","radius_m":12,"alt_m":10}},'
    '{"action":"land","params":{}}]'
)
OUT_OF_FENCE = (
    '[{"action":"takeoff","params":{"alt_m":10}},'
    '{"action":"pattern","params":{"shape":"circle","radius_m":150,"alt_m":10}},'
    '{"action":"land","params":{}}]'
)


# -- JSON extraction --------------------------------------------------------

def test_extract_json_fenced_and_bare():
    assert extract_json_array('```json\n[{"action":"land"}]\n```') == [{"action": "land"}]
    assert extract_json_array('sure! [{"action":"land"}] done') == [{"action": "land"}]
    assert extract_json_array("no json here") is None


def test_parse_plan_accepts_parameters_alias():
    plan, errs = parse_plan("x", '[{"action":"takeoff","parameters":{"alt_m":5}}]')
    assert not errs and plan.steps[0].params == {"alt_m": 5}


# -- planner end to end -----------------------------------------------------

def test_planner_accepts_valid_plan(kernel):
    planner = MissionPlanner(ScriptedClient([VALID]), kernel)
    result = planner.plan("circle then land", state())
    assert result.ok
    assert result.plan.status == PlanStatus.DRAFT
    assert [s.action for s in result.plan.steps] == ["takeoff", "pattern", "land"]
    assert result.plan.expanded_waypoints  # forward-sim populated for preview


def test_planner_retries_with_correction(kernel):
    llm = ScriptedClient([OUT_OF_FENCE, VALID])  # first rejected, second fixed
    planner = MissionPlanner(llm, kernel)
    result = planner.plan("big circle", state())
    assert result.ok
    assert result.attempts == 2
    # The correction was fed back into the second call.
    assert "rejected" in llm.calls[1][-1]["content"].lower()


def test_planner_rejects_unfixable(kernel):
    planner = MissionPlanner(ScriptedClient([OUT_OF_FENCE, OUT_OF_FENCE, OUT_OF_FENCE]), kernel)
    result = planner.plan("too big", state())
    assert not result.ok
    assert result.errors


def test_planner_handles_garbage(kernel):
    planner = MissionPlanner(ScriptedClient(["I cannot help", "still no json", "nope"]), kernel)
    result = planner.plan("???", state())
    assert not result.ok


def test_planner_keeps_conversation_history(kernel):
    llm = ScriptedClient([VALID, VALID])
    planner = MissionPlanner(llm, kernel)
    s = state()
    r1 = planner.plan("circle then land", s)
    assert r1.ok and planner.history_length == 2          # user + assistant
    planner.add_execution_feedback(r1.plan)
    assert planner.history_length == 3                    # + execution observation

    planner.plan("now do it again", s)
    msgs = llm.calls[1]                                   # the SECOND LLM call
    assert any(m["content"] == "circle then land" for m in msgs)      # prior prompt present
    assert any("execution result" in m["content"] for m in msgs)     # feedback present

    planner.clear_history()
    assert planner.history_length == 0
