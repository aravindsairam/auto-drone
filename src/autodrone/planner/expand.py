"""Forward-simulate a MissionPlan into absolute waypoints.

Walks the plan step-by-step from the drone's current state, tracking a virtual
:class:`Cursor`, and collects every waypoint the plan would reach. Used for:
  * plan validation  (kernel checks every waypoint against the geofence)
  * map preview       (draw the planned path before the operator approves)

Pure given the starting state -- no I/O, no ROS.
"""

from __future__ import annotations

from autodrone.actions import Cursor, resolve_step, validate_action
from autodrone.models import DroneState, MissionPlan


def expand_plan(plan: MissionPlan, state: DroneState) -> list[str]:
    """Validate each step's params, forward-simulate, and populate
    ``plan.expanded_waypoints``. Returns a list of parameter/semantic errors
    (geofence checks are the kernel's job, run separately)."""
    cursor = Cursor(state.lat, state.lon, state.alt_m, state.heading_deg)
    waypoints = []
    errors: list[str] = []

    for i, step in enumerate(plan.steps):
        errs, norm = validate_action(step.action, step.params)
        if errs:
            errors.extend(f"step {i} ({step.action}): {e}" for e in errs)
            continue
        step.params = norm  # persist normalized params
        try:
            resolved = resolve_step(cursor, step.action, norm)
        except Exception as e:  # geometry/expansion failure
            errors.append(f"step {i} ({step.action}): {e}")
            continue
        cursor = resolved.new_cursor
        waypoints.extend(resolved.waypoints)

    plan.expanded_waypoints = waypoints
    return errors
