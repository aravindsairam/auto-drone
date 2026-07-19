"""Action vocabulary: the maneuvers an LLM may emit and the executor runs.

Two concerns live here, deliberately together because they share one definition
of what each maneuver *means*:

  1. ACTION_REGISTRY -- parameter schema + bounds for validation and the prompt.
  2. resolve_step()  -- maneuver semantics: given a virtual cursor (where the
     drone is/will be), return the absolute waypoint(s) the maneuver reaches.

Both the forward-simulator (plan validation / map preview) and the executor call
resolve_step(), so the geometry of "move forward 20 m" is defined exactly once.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

from autodrone.geo import destination_point, normalize_heading
from autodrone.models import Waypoint
from autodrone.patterns import registry as patterns
from autodrone.patterns.base import Anchor


@dataclass(frozen=True)
class Param:
    type: type
    required: bool = True
    default: object = None
    min: float | None = None
    max: float | None = None
    choices: tuple | None = None


DIRECTIONS = ("forward", "backward", "left", "right", "up", "down")

# Maneuvers only. The "pattern" action is validated against the pattern registry.
ACTION_REGISTRY: dict[str, dict[str, Param]] = {
    "takeoff": {"alt_m": Param(float, min=1.0, max=120.0, default=10.0, required=False)},
    "land": {},
    "rtl": {},
    "move": {"direction": Param(str, choices=DIRECTIONS),
             "distance_m": Param(float, min=0.5, max=500.0)},
    "turn": {"degrees": Param(float, min=-360.0, max=360.0)},
    "goto": {"lat": Param(float, min=-90.0, max=90.0),
             "lon": Param(float, min=-180.0, max=180.0),
             "alt_m": Param(float, min=1.0, max=120.0, required=False)},
    "hover": {"duration_s": Param(float, min=1.0, max=300.0, default=5.0, required=False)},
    # pattern params are dynamic -> validated by the pattern registry.
    "pattern": {"shape": Param(str, choices=tuple(patterns.PATTERN_REGISTRY))},
}


class StepKind(str, Enum):
    WAYPOINTS = "waypoints"   # fly the returned waypoints, gated by convergence
    LAND = "land"
    RTL = "rtl"
    HOVER = "hover"


@dataclass(frozen=True)
class Cursor:
    """The drone's predicted pose while walking a plan forward."""

    lat: float
    lon: float
    alt_m: float
    heading_deg: float


@dataclass
class ResolvedStep:
    kind: StepKind
    waypoints: list[Waypoint]
    new_cursor: Cursor
    dwell_s: float = 0.0


def _bearing_for(direction: str, heading_deg: float) -> float:
    return {
        "forward": heading_deg,
        "backward": heading_deg + 180.0,
        "right": heading_deg + 90.0,
        "left": heading_deg - 90.0,
    }[direction]


def validate_action(name: str, params: dict) -> tuple[list[str], dict]:
    """Return (errors, normalized_params) for a single action."""
    if name not in ACTION_REGISTRY:
        return [f"unknown action {name!r}; known: {sorted(ACTION_REGISTRY)}"], {}
    if name == "pattern":
        return _validate_pattern_action(params)

    schema = ACTION_REGISTRY[name]
    errors, out = [], {}
    for key in params:
        if key not in schema:
            errors.append(f"{name}: unknown parameter {key!r}")
    for key, spec in schema.items():
        if key in params and params[key] is not None:
            val = params[key]
            if spec.type is float and isinstance(val, int) and not isinstance(val, bool):
                val = float(val)
            if not isinstance(val, spec.type):
                errors.append(f"{name}.{key}: expected {spec.type.__name__}")
                continue
            if spec.choices and val not in spec.choices:
                errors.append(f"{name}.{key}: must be one of {spec.choices}")
            if spec.min is not None and val < spec.min:
                errors.append(f"{name}.{key}: {val} < min {spec.min}")
            if spec.max is not None and val > spec.max:
                errors.append(f"{name}.{key}: {val} > max {spec.max}")
            out[key] = val
        elif spec.required and spec.default is None:
            errors.append(f"{name}: missing required parameter {key!r}")
        else:
            out[key] = spec.default
    return errors, out


def _validate_pattern_action(params: dict) -> tuple[list[str], dict]:
    if "shape" not in params:
        return ["pattern: missing required parameter 'shape'"], {}
    shape = params["shape"]
    pat_params = {k: v for k, v in params.items() if k != "shape"}
    errors, norm = patterns.validate_params(shape, pat_params)
    norm["shape"] = shape
    return errors, norm


def resolve_step(cursor: Cursor, name: str, params: dict) -> ResolvedStep:
    """Apply a (validated) action to the cursor; return waypoint(s) + new cursor.

    Pattern alt and goto/takeoff alt default to the cursor's current altitude
    when omitted.
    """
    if name == "takeoff":
        alt = params.get("alt_m") or 10.0
        nc = replace(cursor, alt_m=alt)
        return ResolvedStep(StepKind.WAYPOINTS,
                            [Waypoint(cursor.lat, cursor.lon, alt, cursor.heading_deg)], nc)

    if name == "land":
        return ResolvedStep(StepKind.LAND, [], replace(cursor, alt_m=0.0))

    if name == "rtl":
        return ResolvedStep(StepKind.RTL, [], replace(cursor, alt_m=0.0))

    if name == "hover":
        return ResolvedStep(StepKind.HOVER, [], cursor, dwell_s=float(params.get("duration_s") or 5.0))

    if name == "turn":
        nh = normalize_heading(cursor.heading_deg + params["degrees"])
        nc = replace(cursor, heading_deg=nh)
        return ResolvedStep(StepKind.WAYPOINTS,
                            [Waypoint(cursor.lat, cursor.lon, cursor.alt_m, nh)], nc)

    if name == "move":
        direction, dist = params["direction"], params["distance_m"]
        if direction == "up":
            nc = replace(cursor, alt_m=cursor.alt_m + dist)
        elif direction == "down":
            nc = replace(cursor, alt_m=max(0.0, cursor.alt_m - dist))
        else:
            bearing = _bearing_for(direction, cursor.heading_deg)
            lat, lon = destination_point(cursor.lat, cursor.lon, bearing, dist)
            nc = replace(cursor, lat=lat, lon=lon)
        return ResolvedStep(StepKind.WAYPOINTS,
                            [Waypoint(nc.lat, nc.lon, nc.alt_m, cursor.heading_deg)], nc)

    if name == "goto":
        alt = params.get("alt_m") or cursor.alt_m
        wp = Waypoint(params["lat"], params["lon"], alt, cursor.heading_deg)
        nc = replace(cursor, lat=wp.lat, lon=wp.lon, alt_m=alt)
        return ResolvedStep(StepKind.WAYPOINTS, [wp], nc)

    if name == "pattern":
        shape = params["shape"]
        pat = {k: v for k, v in params.items() if k != "shape"}
        if pat.get("alt_m") is None:
            pat["alt_m"] = cursor.alt_m
        anchor = Anchor(cursor.lat, cursor.lon, pat["alt_m"], cursor.heading_deg)
        wps = patterns.expand(shape, pat, anchor)
        nc = replace(cursor, lat=wps[-1].lat, lon=wps[-1].lon, alt_m=pat["alt_m"])
        return ResolvedStep(StepKind.WAYPOINTS, wps, nc)

    raise ValueError(f"unhandled action {name!r}")


def describe_for_prompt() -> str:
    """LLM-readable catalogue of maneuvers (patterns are listed separately)."""
    lines = []
    for name, schema in ACTION_REGISTRY.items():
        if name == "pattern":
            lines.append("- pattern(shape, ...) -- run a flight pattern; see PATTERNS below")
            continue
        parts = []
        for k, s in schema.items():
            rng = f" {list(s.choices)}" if s.choices else (
                f" [{s.min}..{s.max}]" if s.min is not None else "")
            opt = " (optional)" if not s.required or s.default is not None else ""
            parts.append(f"{k}:{s.type.__name__}{rng}{opt}")
        lines.append(f"- {name}({', '.join(parts)})")
    return "\n".join(lines)
