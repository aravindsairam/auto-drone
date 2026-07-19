"""Core dataclasses shared across the system.

Strongly typed, not dicts. These are the vocabulary every layer speaks:
patterns produce :class:`Waypoint`s, the planner produces a :class:`MissionPlan`
of :class:`MissionStep`s, and the backend reports :class:`DroneState`.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum


@dataclass(frozen=True)
class Waypoint:
    """An absolute GPS target. ``heading_deg`` None means 'keep current'."""

    lat: float
    lon: float
    alt_m: float
    heading_deg: float | None = None
    # Optional per-leg speed cap (m/s). The Safety Kernel clamps it to limits.
    speed_m_s: float | None = None
    # Coverage semantics of the leg *arriving* at this waypoint:
    # "coverage" (application lane) | "turn" (headland turn / transit).
    # Carries no behavior in v1; it is the hook for spray on/off later.
    tag: str | None = None


@dataclass
class DroneState:
    """Point-in-time telemetry snapshot from the backend."""

    lat: float
    lon: float
    alt_m: float                 # AGL
    heading_deg: float
    speed_m_s: float
    armed: bool
    mode: str                    # PX4 nav state, e.g. OFFBOARD / HOLD / LAND
    battery_pct: float
    gps_ok: bool = False
    ekf_ok: bool = False
    home_lat: float | None = None
    home_lon: float | None = None
    home_set: bool = False
    timestamp: float = field(default_factory=time.time)


class StepStatus(str, Enum):
    PENDING = "pending"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    ABORTED = "aborted"


class PlanStatus(str, Enum):
    DRAFT = "draft"               # planned, awaiting approval
    APPROVED = "approved"
    EXECUTING = "executing"
    COMPLETED = "completed"
    ABORTED = "aborted"
    REJECTED = "rejected"         # failed validation or operator declined


@dataclass
class MissionStep:
    """One executable action. ``action`` names an entry in the ActionRegistry;
    ``params`` is validated against that action's schema."""

    action: str
    params: dict
    description: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: StepStatus = StepStatus.PENDING
    telemetry_snapshot: DroneState | None = None


@dataclass
class MissionPlan:
    """An ordered sequence of steps generated from one natural-language prompt."""

    original_prompt: str
    steps: list[MissionStep] = field(default_factory=list)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    status: PlanStatus = PlanStatus.DRAFT
    created_at: float = field(default_factory=time.time)
    # Populated by the Safety Kernel during validation: the full expanded
    # waypoint list (patterns flattened) used for geofence/path checks and the
    # map preview. Kept for audit.
    expanded_waypoints: list[Waypoint] = field(default_factory=list)
    rejection_reason: str | None = None
