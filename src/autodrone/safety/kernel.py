"""SafetyKernel -- the one place that says yes/no to flight.

Owns all three enforcement points, all from a single :class:`SafetyLimits`:

  preflight(state, killswitch)   before arming
  validate_plan(plan, state)     after planning/expansion, before approval
  run-time gates                 used by the executor/backend each control tick:
      speed caps (Auterion GotoControlLimits)
      converged() (Auterion LocalPositionAssessor: position+velocity+heading)

Nothing else may define or check a limit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from autodrone.geo import haversine_distance, heading_error_deg
from autodrone.models import DroneState, MissionPlan, Waypoint
from autodrone.safety.geofence import Cylinder
from autodrone.safety.killswitch import KillSwitch
from autodrone.safety.limits import SafetyLimits


@dataclass
class GateResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.ok

    @classmethod
    def passed(cls) -> "GateResult":
        return cls(True, [])

    @classmethod
    def failed(cls, *reasons: str) -> "GateResult":
        return cls(False, list(reasons))


class SafetyKernel:
    def __init__(self, limits: SafetyLimits) -> None:
        self.limits = limits

    # -- geofence -----------------------------------------------------------

    def cylinder(self, state: DroneState) -> Cylinder:
        """Geofence cylinder anchored at home (falls back to current position
        if home isn't set -- preflight will have already rejected that case)."""
        lat = state.home_lat if state.home_lat is not None else state.lat
        lon = state.home_lon if state.home_lon is not None else state.lon
        return Cylinder(
            home_lat=lat, home_lon=lon,
            max_radius_m=self.limits.max_radius_from_home_m,
            min_alt_m=self.limits.min_altitude_m,
            max_alt_m=self.limits.max_altitude_m,
        )

    # -- gate 1: preflight --------------------------------------------------

    def preflight(self, state: DroneState, killswitch: KillSwitch) -> GateResult:
        reasons: list[str] = []
        if state.battery_pct < self.limits.min_battery_pct:
            reasons.append(
                f"battery {state.battery_pct:.0f}% < min {self.limits.min_battery_pct:.0f}%")
        if self.limits.require_gps_lock and not state.gps_ok:
            reasons.append("GPS not locked")
        if self.limits.require_gps_lock and not state.ekf_ok:
            reasons.append("EKF/estimator not healthy")
        if self.limits.require_home_set and not state.home_set:
            reasons.append("home position not set")
        if self.limits.require_killswitch_armed and not killswitch.armed:
            reasons.append("kill-switch not armed")
        if killswitch.is_tripped():
            reasons.append(f"kill-switch tripped: {killswitch.reason}")
        return GateResult(not reasons, reasons)

    # -- gate 2: plan validation -------------------------------------------

    def check_waypoints(self, waypoints: list[Waypoint], state: DroneState) -> GateResult:
        """Every waypoint inside the cylinder; count and total path length sane."""
        reasons: list[str] = []
        if not waypoints:
            return GateResult.failed("plan expands to zero waypoints")
        if len(waypoints) > self.limits.max_waypoints:
            reasons.append(
                f"{len(waypoints)} waypoints exceeds max {self.limits.max_waypoints}")
        cyl = self.cylinder(state)
        for i, wp in enumerate(waypoints):
            v = cyl.violation(wp)
            if v:
                reasons.append(f"waypoint {i}: {v}")
        path = self._path_length_m(state, waypoints)
        if path > self.limits.max_path_length_m:
            reasons.append(
                f"path length {path:.0f} m exceeds max {self.limits.max_path_length_m:.0f} m")
        # Cap the number of geofence reasons surfaced so a wild plan stays readable.
        if len(reasons) > 12:
            reasons = reasons[:12] + [f"... and {len(reasons) - 12} more"]
        return GateResult(not reasons, reasons)

    def validate_plan(self, plan: MissionPlan, state: DroneState) -> GateResult:
        """Validate a plan whose ``expanded_waypoints`` have been populated."""
        return self.check_waypoints(plan.expanded_waypoints, state)

    @staticmethod
    def _path_length_m(state: DroneState, waypoints: list[Waypoint]) -> float:
        total = 0.0
        prev_lat, prev_lon = state.lat, state.lon
        for wp in waypoints:
            total += haversine_distance(prev_lat, prev_lon, wp.lat, wp.lon)
            prev_lat, prev_lon = wp.lat, wp.lon
        return total

    # -- gate 3: run-time ---------------------------------------------------

    @property
    def approval_required(self) -> bool:
        return self.limits.require_human_approval

    def clamp_horizontal_speed(self, requested: float | None) -> float:
        cap = self.limits.max_horizontal_speed_m_s
        return cap if requested is None else min(requested, cap)

    def clamp_vertical_speed(self, requested: float | None) -> float:
        cap = self.limits.max_vertical_speed_m_s
        return cap if requested is None else min(requested, cap)

    def position_error_m(self, state: DroneState, target: Waypoint) -> float:
        horiz = haversine_distance(state.lat, state.lon, target.lat, target.lon)
        vert = abs(state.alt_m - target.alt_m)
        return math.hypot(horiz, vert)

    def is_position_within_threshold(self, state: DroneState, target: Waypoint) -> bool:
        return self.position_error_m(state, target) <= self.limits.position_threshold_m

    def is_velocity_under_threshold(self, state: DroneState) -> bool:
        return state.speed_m_s <= self.limits.velocity_threshold_m_s

    def is_heading_within_threshold(self, state: DroneState, target: Waypoint) -> bool:
        if target.heading_deg is None:
            return True
        return heading_error_deg(target.heading_deg, state.heading_deg) <= self.limits.heading_threshold_deg

    def converged(self, state: DroneState, target: Waypoint) -> bool:
        """Auterion gate: arrived only when position AND velocity AND heading
        are all within threshold. The executor will not advance until this holds."""
        return (
            self.is_position_within_threshold(state, target)
            and self.is_velocity_under_threshold(state)
            and self.is_heading_within_threshold(state, target)
        )
