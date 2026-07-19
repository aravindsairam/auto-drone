"""Pattern registry: name -> generator + validated parameter schema.

This is the single place that knows what shapes exist and what parameters they
take. The Safety Kernel/validator and the LLM planner both read from here, so a
new pattern is added in exactly one spot.

``alt_m`` is a parameter of every pattern. When the operator/LLM omits it, the
executor fills it from the drone's current altitude before expansion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from autodrone.patterns import coverage, geometric
from autodrone.patterns import text as text_pattern
from autodrone.patterns.base import Anchor
from autodrone.models import Waypoint


@dataclass(frozen=True)
class Param:
    type: type
    required: bool = True
    default: Any = None
    min: float | None = None
    max: float | None = None
    choices: tuple | None = None


@dataclass(frozen=True)
class PatternDef:
    description: str
    params: dict[str, Param]
    builder: Callable[[Anchor, dict], list[Waypoint]]


_ALT = Param(float, required=False, default=None, min=1.0, max=120.0)
_SWATH = Param(float, required=False, default=5.0, min=0.5, max=50.0)
_OVERLAP = Param(float, required=False, default=0.2, min=0.0, max=0.9)


PATTERN_REGISTRY: dict[str, PatternDef] = {
    "circle": PatternDef(
        "Fly the perimeter of a circle of the given radius, centred on the drone.",
        {"radius_m": Param(float, min=1.0, max=200.0), "alt_m": _ALT,
         "n_points": Param(int, required=False, default=36, min=8, max=360)},
        lambda a, p: geometric.circle(a, p["radius_m"], p["alt_m"], p["n_points"]),
    ),
    "square": PatternDef(
        "Fly the perimeter of a square of the given side length, centred on the drone.",
        {"side_m": Param(float, min=1.0, max=400.0), "alt_m": _ALT},
        lambda a, p: geometric.square(a, p["side_m"], p["alt_m"]),
    ),
    "rectangle": PatternDef(
        "Fly the perimeter of a rectangle (length along heading, width across).",
        {"length_m": Param(float, min=1.0, max=400.0),
         "width_m": Param(float, min=1.0, max=400.0), "alt_m": _ALT},
        lambda a, p: geometric.rectangle(a, p["length_m"], p["width_m"], p["alt_m"]),
    ),
    "polygon": PatternDef(
        "Fly a regular polygon perimeter with N sides on a circle of given radius.",
        {"radius_m": Param(float, min=1.0, max=200.0),
         "sides": Param(int, min=3, max=12), "alt_m": _ALT},
        lambda a, p: geometric.polygon(a, p["radius_m"], p["sides"], p["alt_m"]),
    ),
    # Generic area coverage over a rectangle -- the "cleaning"/survey demo.
    "area_coverage": PatternDef(
        "Back-and-forth (boustrophedon) coverage of a length x width rectangle.",
        {"length_m": Param(float, min=1.0, max=400.0),
         "width_m": Param(float, min=1.0, max=400.0),
         "swath_width_m": _SWATH, "overlap": _OVERLAP, "alt_m": _ALT},
        lambda a, p: coverage.boustrophedon(
            a, p["length_m"], p["width_m"], p["swath_width_m"], p["overlap"], p["alt_m"]),
    ),
    # Spell a word/name as a ground track (view on the map).
    "text": PatternDef(
        "Fly a word or name as a GPS ground track (letters A-Z, digits, spaces); "
        "reads north-up on the map. params: text, char_height_m.",
        # Default big: small letters (< ~8 m) blur under the convergence
        # tolerance and read as a zigzag on the map.
        {"text": Param(str),
         "char_height_m": Param(float, required=False, default=10.0, min=5.0, max=40.0),
         "alt_m": _ALT},
        lambda a, p: text_pattern.text(a, p["text"], p["char_height_m"], p["alt_m"]),
    ),
    # Agriculture: cover a circular field of given radius.
    "agri_coverage": PatternDef(
        "Cover a circular field of given radius (agriculture). mode: "
        "boustrophedon (standard) | concentric | spiral.",
        {"radius_m": Param(float, min=1.0, max=300.0),
         "swath_width_m": _SWATH, "overlap": _OVERLAP,
         "mode": Param(str, required=False, default="boustrophedon",
                       choices=("boustrophedon", "concentric", "spiral")),
         "alt_m": _ALT},
        lambda a, p: coverage.circular_coverage(
            a, p["radius_m"], p["swath_width_m"], p["overlap"], p["alt_m"], p["mode"]),
    ),
    # Agriculture: cover an arbitrary field polygon (absolute GPS ring).
    # World-anchored, NOT drone-centred: the anchor is ignored. Lanes follow
    # angle_deg (compass; omit = the field's longest edge) inside a headland_m
    # inset (omit = one swath width) where the turns happen.
    "field_coverage": PatternDef(
        "Parallel-swath coverage of a field polygon given as [[lat, lon], ...] "
        "(agriculture spray/seed style). angle_deg: lane compass bearing "
        "(optional, default = longest edge); headland_m: turn margin "
        "(optional, default = swath width).",
        {"polygon": Param(list),
         "swath_width_m": _SWATH, "overlap": _OVERLAP,
         "angle_deg": Param(float, required=False, default=None, min=-360.0, max=360.0),
         "headland_m": Param(float, required=False, default=None, min=0.0, max=100.0),
         "speed_m_s": Param(float, required=False, default=5.0, min=0.5, max=20.0),
         "alt_m": _ALT},
        lambda a, p: coverage.polygon_boustrophedon(
            p["polygon"], p["swath_width_m"], p["overlap"], p["alt_m"],
            angle_deg=p["angle_deg"], headland_m=p["headland_m"],
            speed_m_s=p["speed_m_s"]),
    ),
}


def validate_params(name: str, params: dict) -> tuple[list[str], dict]:
    """Return (errors, normalized_params). Strict: unknown params are errors.

    ``alt_m`` may stay None here (executor fills it from current altitude); all
    other required params must be present and within bounds.
    """
    if name not in PATTERN_REGISTRY:
        return [f"unknown pattern {name!r}; known: {sorted(PATTERN_REGISTRY)}"], {}
    schema = PATTERN_REGISTRY[name].params
    errors: list[str] = []
    out: dict = {}

    for key in params:
        if key not in schema:
            errors.append(f"{name}: unknown parameter {key!r}")

    for key, spec in schema.items():
        if key in params and params[key] is not None:
            val = params[key]
            if spec.type is float and isinstance(val, int) and not isinstance(val, bool):
                val = float(val)
            if not isinstance(val, spec.type) or isinstance(val, bool) and spec.type is not bool:
                errors.append(f"{name}.{key}: expected {spec.type.__name__}, got {type(val).__name__}")
                continue
            if spec.choices is not None and val not in spec.choices:
                errors.append(f"{name}.{key}: must be one of {spec.choices}, got {val!r}")
            if spec.min is not None and val < spec.min:
                errors.append(f"{name}.{key}: {val} < min {spec.min}")
            if spec.max is not None and val > spec.max:
                errors.append(f"{name}.{key}: {val} > max {spec.max}")
            out[key] = val
        elif spec.required and spec.default is None and key != "alt_m":
            errors.append(f"{name}: missing required parameter {key!r}")
        else:
            out[key] = spec.default
    return errors, out


def expand(name: str, params: dict, anchor: Anchor) -> list[Waypoint]:
    """Validate + build the absolute-GPS waypoint list for a pattern."""
    errors, norm = validate_params(name, params)
    if errors:
        raise ValueError("; ".join(errors))
    if norm.get("alt_m") is None:
        raise ValueError(f"{name}: alt_m must be resolved before expansion")
    return PATTERN_REGISTRY[name].builder(anchor, norm)


def describe_for_prompt() -> str:
    """Human/LLM-readable catalogue of patterns and their parameters."""
    lines = []
    for name, d in PATTERN_REGISTRY.items():
        parts = []
        for k, s in d.params.items():
            rng = ""
            if s.choices:
                rng = f" {list(s.choices)}"
            elif s.min is not None or s.max is not None:
                rng = f" [{s.min}..{s.max}]"
            opt = "" if s.required and s.default is None else " (optional)"
            parts.append(f"{k}:{s.type.__name__}{rng}{opt}")
        lines.append(f"- {name}({', '.join(parts)}) -- {d.description}")
    return "\n".join(lines)
