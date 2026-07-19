"""In-process kinematic sim backend (no ROS, no PX4).

A simple first-order integrator that drives the drone toward the streamed
setpoint under the given speed caps. It mirrors the *control structure* of the
real ROS2 backend (a background streaming loop + telemetry), so the executor
runs identical code against both. Used for executor tests and offline demos.

``time_scale`` > 1 makes the sim run faster than real time (tests use this).
"""

from __future__ import annotations

import asyncio

from autodrone.geo import (
    destination_point,
    haversine_distance,
    initial_bearing,
    normalize_angle_deg,
    normalize_heading,
)
from autodrone.models import DroneState, Waypoint


class SimBackend:
    def __init__(self, home_lat: float, home_lon: float, *, control_hz: float = 20.0,
                 time_scale: float = 1.0, battery_pct: float = 100.0) -> None:
        self._lat = home_lat
        self._lon = home_lon
        self._alt = 0.0
        self._heading = 0.0
        self._speed = 0.0
        self._armed = False
        self._mode = "HOLD"
        self._battery = battery_pct
        self.home_lat = home_lat
        self.home_lon = home_lon

        self._dt = 1.0 / control_hz
        self._time_scale = time_scale
        self._target: Waypoint | None = None
        self._caps = (3.0, 1.5, 30.0)  # h_speed, v_speed, yaw_rate (overwritten by set_target)
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    # -- DroneBackend ------------------------------------------------------

    async def connect(self) -> None:
        return None

    async def get_state(self) -> DroneState:
        return DroneState(
            lat=self._lat, lon=self._lon, alt_m=self._alt, heading_deg=self._heading,
            speed_m_s=self._speed, armed=self._armed, mode=self._mode,
            battery_pct=self._battery, gps_ok=True, ekf_ok=True,
            home_lat=self.home_lat, home_lon=self.home_lon, home_set=True,
        )

    async def arm(self) -> None:
        self._armed = True

    async def disarm(self) -> None:
        self._armed = False
        self._mode = "HOLD"

    async def start_offboard(self) -> None:
        self._armed = True  # executor engages via start_offboard (no separate arm())
        self._mode = "OFFBOARD"
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._integrate())

    async def stop_offboard(self) -> None:
        self._mode = "HOLD"
        self._target = None
        if self._task:
            self._task.cancel()
            self._task = None

    async def set_target(self, wp, max_h_speed, max_v_speed, max_yaw_rate_deg_s) -> None:
        self._target = wp
        self._caps = (max_h_speed, max_v_speed, max_yaw_rate_deg_s)

    async def land(self) -> None:
        self._mode = "LAND"
        self._target = None
        # Descend to ground quickly, then disarm.
        while self._alt > 0.05:
            self._alt = max(0.0, self._alt - self._caps[1] * self._dt)
            await asyncio.sleep(self._dt / self._time_scale)
        self._alt = 0.0
        self._speed = 0.0
        self._armed = False

    async def rtl(self) -> None:
        self._target = None
        # Fly home at altitude, then land.
        home = Waypoint(self.home_lat, self.home_lon, self._alt, self._heading)
        await self.start_offboard()
        await self.set_target(home, *self._caps)
        while haversine_distance(self._lat, self._lon, self.home_lat, self.home_lon) > 0.5:
            await asyncio.sleep(self._dt / self._time_scale)
        await self.land()

    async def hold(self) -> None:
        self._mode = "HOLD"
        self._target = Waypoint(self._lat, self._lon, self._alt, self._heading)

    async def emergency_stop(self, action: str) -> None:
        if action == "land":
            await self.land()
        else:
            await self.hold()

    # -- integrator --------------------------------------------------------

    async def _integrate(self) -> None:
        try:
            while True:
                await asyncio.sleep(self._dt / self._time_scale)
                self._step()
        except asyncio.CancelledError:
            pass

    def _step(self) -> None:
        tgt = self._target
        h_cap, v_cap, yaw_cap = self._caps
        if tgt is None:
            self._speed = 0.0
            return
        # Horizontal motion toward target.
        dist = haversine_distance(self._lat, self._lon, tgt.lat, tgt.lon)
        h_inst = 0.0
        if dist > 1e-6:
            step = min(dist, h_cap * self._dt)
            bearing = initial_bearing(self._lat, self._lon, tgt.lat, tgt.lon)
            self._lat, self._lon = destination_point(self._lat, self._lon, bearing, step)
            h_inst = step / self._dt
        # Vertical motion.
        dalt = tgt.alt_m - self._alt
        if abs(dalt) > 1e-6:
            step = min(abs(dalt), v_cap * self._dt)
            self._alt += step if dalt > 0 else -step
        # Heading.
        if tgt.heading_deg is not None:
            err = normalize_angle_deg(tgt.heading_deg - self._heading)
            if abs(err) > 1e-6:
                step = min(abs(err), yaw_cap * self._dt)
                self._heading = normalize_heading(self._heading + (step if err > 0 else -step))
        self._speed = h_inst
