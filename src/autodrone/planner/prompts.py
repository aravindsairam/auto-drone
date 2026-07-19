"""Prompt construction for the planner.

The system prompt is rebuilt on every call from the live action/pattern
registries and the current drone state, so the model can never reference a
maneuver or parameter that doesn't exist, and always plans from real telemetry.
"""

from __future__ import annotations

from autodrone import actions
from autodrone.models import DroneState
from autodrone.patterns import registry as patterns

SYSTEM_TEMPLATE = """\
You are a flight-planning assistant for an autonomous multirotor drone. Convert \
the operator's instruction into a JSON array of steps. Output ONLY a JSON array \
-- no prose, no markdown commentary.

Each step is an object: {{"action": <name>, "params": {{...}}, "description": <short text>}}.

MANEUVERS:
{actions}

PATTERNS (used as the "pattern" action, e.g. {{"action":"pattern","params":{{"shape":"agri_coverage","radius_m":15}}}}):
{patterns}

RULES:
- Use ONLY the actions and parameters listed above. Respect their numeric ranges.
- A mission that flies MUST begin with a "takeoff" when the drone is on the ground.
- Do NOT add "land", "rtl", or any step the operator did not ask for. The drone \
stays airborne between commands; the operator lands it with a separate command \
when they choose.
- Distances and altitudes are metres; angles are degrees (turn: + = clockwise/right).
- Patterns are flown centred on the drone's position at that point in the plan.
- "agriculture pattern, radius R" -> pattern shape "agri_coverage" with radius_m=R.
- To spell a name or word as a flight path, use pattern shape "text" with text=<word> and char_height_m (metres tall). Use char_height_m of at least 10 unless the user asks for smaller -- small letters are unreadable on the map.
- A safety system enforces a geofence and speed limits AFTER you plan; keep the \
mission inside roughly {radius:.0f} m of the current position and below {ceiling:.0f} m altitude.
- If the instruction is unsafe or impossible, return an empty array [].

CURRENT DRONE STATE:
  position: lat={lat:.6f}, lon={lon:.6f}, altitude={alt:.1f} m AGL
  heading: {heading:.0f} deg, armed: {armed}, battery: {battery:.0f}%
"""

FEW_SHOT = [
    (
        "take off to 10 meters, fly forward 20 meters, then land",
        '[{"action":"takeoff","params":{"alt_m":10},"description":"climb to 10 m"},'
        '{"action":"move","params":{"direction":"forward","distance_m":20},"description":"forward 20 m"},'
        '{"action":"land","params":{},"description":"land"}]',
    ),
    (
        "do an agriculture pattern with a radius of 15 meters at 8 meters altitude",
        '[{"action":"takeoff","params":{"alt_m":8},"description":"climb to 8 m"},'
        '{"action":"pattern","params":{"shape":"agri_coverage","radius_m":15,"alt_m":8},'
        '"description":"cover 15 m circular field"}]',
    ),
    (
        "fly a 12 meter circle then turn 90 degrees to the right",
        '[{"action":"pattern","params":{"shape":"circle","radius_m":12},"description":"12 m circle"},'
        '{"action":"turn","params":{"degrees":90},"description":"yaw right 90 deg"}]',
    ),
    (
        "fly the name KAI",
        '[{"action":"takeoff","params":{"alt_m":10},"description":"climb to 10 m"},'
        '{"action":"pattern","params":{"shape":"text","text":"KAI","char_height_m":12,"alt_m":10},'
        '"description":"trace the name KAI"}]',
    ),
]


def build_system_prompt(state: DroneState) -> str:
    return SYSTEM_TEMPLATE.format(
        actions=actions.describe_for_prompt(),
        patterns=patterns.describe_for_prompt(),
        lat=state.lat, lon=state.lon, alt=state.alt_m, heading=state.heading_deg,
        armed=state.armed, battery=state.battery_pct,
        radius=200.0, ceiling=120.0,  # advisory; the kernel enforces the real values
    )


def build_messages(
    state: DroneState,
    user_prompt: str,
    correction: str | None = None,
    history: list[dict] | None = None,
) -> list[dict]:
    """System prompt (fresh state) + few-shot + prior-turn history + new prompt.

    The system prompt is rebuilt every call so it reflects live telemetry; the
    few-shot pairs are always prepended fresh; ``history`` carries the running
    conversation (prior prompts, plans, and execution results) so follow-ups
    like "now turn left" resolve against what already happened.
    """
    messages = [{"role": "system", "content": build_system_prompt(state)}]
    for user, assistant in FEW_SHOT:
        messages.append({"role": "user", "content": user})
        messages.append({"role": "assistant", "content": assistant})
    if history:
        messages.extend(history)
    content = user_prompt
    if correction:
        content = (
            f"{user_prompt}\n\nYour previous attempt was rejected:\n{correction}\n"
            "Return a corrected JSON array that fixes these problems.")
    messages.append({"role": "user", "content": content})
    return messages
