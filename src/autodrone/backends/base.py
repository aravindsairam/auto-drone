"""DroneBackend -- the boundary between flight logic and the autopilot.

The backend is deliberately "dumb": it streams whatever position setpoint it was
last told to (PX4 OFFBOARD requires continuous setpoints) and executes mode
commands. ALL gating -- wait-for-convergence, speed clamping, abort -- lives in
the executor + Safety Kernel, so the same control discipline applies no matter
which backend (sim, ROS2/PX4, ...) is plugged in.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from autodrone.models import DroneState, Waypoint


class DroneBackend(ABC):
    @abstractmethod
    async def connect(self) -> None:
        """Establish the link and begin receiving telemetry."""

    @abstractmethod
    async def get_state(self) -> DroneState:
        """Latest telemetry snapshot."""

    @abstractmethod
    async def arm(self) -> None: ...

    @abstractmethod
    async def disarm(self) -> None: ...

    @abstractmethod
    async def start_offboard(self) -> None:
        """Enter OFFBOARD and start streaming the current setpoint at >=10 Hz."""

    @abstractmethod
    async def stop_offboard(self) -> None: ...

    @abstractmethod
    async def set_target(
        self, wp: Waypoint, max_h_speed: float, max_v_speed: float, max_yaw_rate_deg_s: float
    ) -> None:
        """Update the streamed setpoint. Non-blocking; the executor polls
        get_state() and decides when the target is reached."""

    @abstractmethod
    async def land(self) -> None: ...

    @abstractmethod
    async def rtl(self) -> None:
        """Return to launch and land."""

    @abstractmethod
    async def hold(self) -> None:
        """Stop and loiter at the current position."""

    @abstractmethod
    async def emergency_stop(self, action: str) -> None:
        """Immediate failsafe: 'land' or 'hold'. Overrides any mission."""
