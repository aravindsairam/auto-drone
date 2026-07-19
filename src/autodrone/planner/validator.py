"""Parse an LLM response into a MissionPlan and validate it.

Validation is layered:
  1. JSON extraction  -- tolerate markdown fences / surrounding prose.
  2. Structural parse -- a list of {action, params, description?} objects.
  3. Parameter check  -- via the action/pattern registries (expand_plan).
  4. Safety gates     -- geofence/path/altitude via the Safety Kernel.

A plan only becomes APPROVABLE if all four pass. Errors are returned as text so
the planner can feed them back to the LLM for a corrected retry.
"""

from __future__ import annotations

import json

from autodrone.models import DroneState, MissionPlan, MissionStep, PlanStatus
from autodrone.planner.expand import expand_plan
from autodrone.safety.kernel import SafetyKernel


def extract_json_array(text: str) -> list | None:
    """Pull a JSON array out of an LLM response (fenced block or bare)."""
    if not text:
        return None
    candidates = []
    if "```" in text:
        for chunk in text.split("```"):
            chunk = chunk.strip()
            if chunk.startswith("json"):
                chunk = chunk[4:].strip()
            if chunk.startswith("["):
                candidates.append(chunk)
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end != -1 and end > start:
        candidates.append(text[start:end + 1])
    for c in candidates:
        try:
            parsed = json.loads(c)
            if isinstance(parsed, list):
                return parsed
        except (json.JSONDecodeError, ValueError):
            continue
    return None


def parse_plan(prompt: str, llm_text: str) -> tuple[MissionPlan | None, list[str]]:
    arr = extract_json_array(llm_text)
    if arr is None:
        return None, ["could not parse a JSON array of steps from the model output"]
    plan = MissionPlan(original_prompt=prompt)
    errors: list[str] = []
    for i, item in enumerate(arr):
        if not isinstance(item, dict) or "action" not in item:
            errors.append(f"step {i}: each step must be an object with an 'action'")
            continue
        params = item.get("params") or item.get("parameters") or {}
        if not isinstance(params, dict):
            errors.append(f"step {i}: 'params' must be an object")
            continue
        plan.steps.append(MissionStep(
            action=str(item["action"]),
            params=dict(params),
            description=str(item.get("description", "")),
        ))
    if not plan.steps and not errors:
        errors.append("plan contains no steps")
    return (plan if plan.steps else None), errors


def validate_plan(plan: MissionPlan, state: DroneState, kernel: SafetyKernel) -> list[str]:
    """Parameter + safety validation. Populates plan.expanded_waypoints.
    Returns [] if the plan is safe to approve; otherwise reasons."""
    errors = expand_plan(plan, state)
    if errors:
        plan.status = PlanStatus.REJECTED
        plan.rejection_reason = "; ".join(errors)
        return errors
    gate = kernel.check_waypoints(plan.expanded_waypoints, state)
    if not gate.ok:
        plan.status = PlanStatus.REJECTED
        plan.rejection_reason = "; ".join(gate.reasons)
        return gate.reasons
    return []
