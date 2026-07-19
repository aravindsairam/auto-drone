"""SafetyLimits -- the typed, validated view of ``configs/safety.yaml``.

This dataclass is the single source of truth at runtime. The Safety Kernel
reads it at plan-time; the executor/backend read the *same* object so plan-time
and run-time limits can never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

_DEFAULT_PATH = Path(__file__).resolve().parents[3] / "configs" / "safety.yaml"


@dataclass(frozen=True)
class SafetyLimits:
    # geofence (cylinder around home)
    max_radius_from_home_m: float
    min_altitude_m: float
    max_altitude_m: float
    # speed caps (Auterion GotoControlLimits)
    max_horizontal_speed_m_s: float
    max_vertical_speed_m_s: float
    max_heading_rate_deg_s: float
    # convergence gates (Auterion LocalPositionAssessor)
    position_threshold_m: float
    velocity_threshold_m_s: float
    heading_threshold_deg: float
    arrival_timeout_s: float
    # preflight
    min_battery_pct: float
    require_gps_lock: bool
    require_home_set: bool
    require_killswitch_armed: bool
    # mission
    max_path_length_m: float
    max_waypoints: int
    require_human_approval: bool
    # failsafe actions
    on_geofence_breach: str
    on_low_battery: str
    on_offboard_loss: str
    on_convergence_timeout: str
    killswitch_action: str
    # web-dashboard deadman (only enforced when the web server is running)
    on_client_loss: str = "hold"
    client_loss_timeout_s: float = 10.0

    @classmethod
    def from_yaml(cls, path: str | Path | None = None) -> "SafetyLimits":
        path = Path(path) if path else _DEFAULT_PATH
        with open(path) as f:
            raw = yaml.safe_load(f)
        try:
            limits = cls(
                max_radius_from_home_m=float(raw["geofence"]["max_radius_from_home_m"]),
                min_altitude_m=float(raw["geofence"]["min_altitude_m"]),
                max_altitude_m=float(raw["geofence"]["max_altitude_m"]),
                max_horizontal_speed_m_s=float(raw["speed"]["max_horizontal_speed_m_s"]),
                max_vertical_speed_m_s=float(raw["speed"]["max_vertical_speed_m_s"]),
                max_heading_rate_deg_s=float(raw["speed"]["max_heading_rate_deg_s"]),
                position_threshold_m=float(raw["convergence"]["position_threshold_m"]),
                velocity_threshold_m_s=float(raw["convergence"]["velocity_threshold_m_s"]),
                heading_threshold_deg=float(raw["convergence"]["heading_threshold_deg"]),
                arrival_timeout_s=float(raw["convergence"]["arrival_timeout_s"]),
                min_battery_pct=float(raw["preflight"]["min_battery_pct"]),
                require_gps_lock=bool(raw["preflight"]["require_gps_lock"]),
                require_home_set=bool(raw["preflight"]["require_home_set"]),
                require_killswitch_armed=bool(raw["preflight"]["require_killswitch_armed"]),
                max_path_length_m=float(raw["mission"]["max_path_length_m"]),
                max_waypoints=int(raw["mission"]["max_waypoints"]),
                require_human_approval=bool(raw["mission"]["require_human_approval"]),
                on_geofence_breach=str(raw["failsafe"]["on_geofence_breach"]),
                on_low_battery=str(raw["failsafe"]["on_low_battery"]),
                on_offboard_loss=str(raw["failsafe"]["on_offboard_loss"]),
                on_convergence_timeout=str(raw["failsafe"]["on_convergence_timeout"]),
                killswitch_action=str(raw["failsafe"]["killswitch_action"]),
                # Optional (web mode only) so pre-dashboard configs keep loading.
                on_client_loss=str(raw["failsafe"].get("on_client_loss", "hold")),
                client_loss_timeout_s=float(raw["failsafe"].get("client_loss_timeout_s", 10.0)),
            )
        except KeyError as e:
            raise ValueError(f"safety.yaml missing required key: {e}") from e
        limits.validate()
        return limits

    def validate(self) -> None:
        """Sanity-check the config itself -- a misconfigured limit is a hazard."""
        if self.min_altitude_m < 0:
            raise ValueError("min_altitude_m must be >= 0")
        if self.max_altitude_m <= self.min_altitude_m:
            raise ValueError("max_altitude_m must exceed min_altitude_m")
        if self.max_radius_from_home_m <= 0:
            raise ValueError("max_radius_from_home_m must be > 0")
        for name in ("max_horizontal_speed_m_s", "max_vertical_speed_m_s",
                     "max_heading_rate_deg_s", "position_threshold_m",
                     "velocity_threshold_m_s", "heading_threshold_deg", "arrival_timeout_s"):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be > 0")
        for name in ("on_geofence_breach", "on_offboard_loss",
                     "on_convergence_timeout", "on_low_battery", "on_client_loss"):
            if getattr(self, name) not in ("hold", "land", "rtl"):
                raise ValueError(f"{name} must be hold|land|rtl")
        if self.killswitch_action not in ("hold", "land"):
            raise ValueError("killswitch_action must be hold|land")
        if self.client_loss_timeout_s <= 0:
            raise ValueError("client_loss_timeout_s must be > 0")
