"""Cylinder geofence: a horizontal radius around home + an altitude band.

Pure, side-effect-free containment checks. The kernel uses these at plan-time
(reject any plan that leaves the cylinder) and the executor may re-check at
run-time (breach -> failsafe).
"""

from __future__ import annotations

from dataclasses import dataclass

from autodrone.geo import haversine_distance
from autodrone.models import Waypoint


@dataclass(frozen=True)
class Cylinder:
    home_lat: float
    home_lon: float
    max_radius_m: float
    min_alt_m: float
    max_alt_m: float

    def horizontal_distance_m(self, lat: float, lon: float) -> float:
        return haversine_distance(self.home_lat, self.home_lon, lat, lon)

    def contains(self, lat: float, lon: float, alt_m: float) -> bool:
        return (
            self.horizontal_distance_m(lat, lon) <= self.max_radius_m
            and self.min_alt_m <= alt_m <= self.max_alt_m
        )

    def violation(self, wp: Waypoint) -> str | None:
        """Human-readable reason a waypoint is out of bounds, or None if OK."""
        d = self.horizontal_distance_m(wp.lat, wp.lon)
        if d > self.max_radius_m:
            return f"{d:.1f} m from home exceeds radius {self.max_radius_m:.1f} m"
        if wp.alt_m < self.min_alt_m:
            return f"altitude {wp.alt_m:.1f} m below floor {self.min_alt_m:.1f} m"
        if wp.alt_m > self.max_alt_m:
            return f"altitude {wp.alt_m:.1f} m above ceiling {self.max_alt_m:.1f} m"
        return None
