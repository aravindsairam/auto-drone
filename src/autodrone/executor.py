"""MissionExecutor -- runs an APPROVED plan under the Safety Kernel's gates.

The control discipline is Auterion's, applied per waypoint:

    set_target(wp)  ->  stream  ->  wait until converged()  ->  next

"converged" means position AND velocity AND heading are all within threshold
(SafetyKernel.converged). The executor never advances early. Every wait loop is
also watching three escapes, checked every control tick:

    * kill-switch tripped / abort requested  -> emergency_stop (mid-step)
    * waypoint not reached within timeout     -> on_convergence_timeout failsafe
    * drifted outside the geofence            -> on_geofence_breach failsafe

On any failure the plan is aborted and the configured failsafe is commanded.
"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from autodrone.actions import Cursor, ResolvedStep, StepKind, resolve_step
from autodrone.backends.base import DroneBackend
from autodrone.models import DroneState, MissionPlan, PlanStatus, StepStatus, Waypoint
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.killswitch import KillSwitch

ProgressCb = Callable[[dict], None] | Callable[[dict], Awaitable[None]]


class ExecutionError(Exception):
    """Base for run-time aborts; carries the failsafe action to command."""

    def __init__(self, message: str, failsafe: str) -> None:
        super().__init__(message)
        self.failsafe = failsafe


class AbortRequested(ExecutionError):
    pass


class ConvergenceTimeout(ExecutionError):
    pass


class GeofenceBreach(ExecutionError):
    pass


class MissionExecutor:
    def __init__(
        self,
        backend: DroneBackend,
        kernel: SafetyKernel,
        killswitch: KillSwitch,
        *,
        control_hz: float = 10.0,
        progress: ProgressCb | None = None,
    ) -> None:
        self.backend = backend
        self.kernel = kernel
        self.killswitch = killswitch
        self._poll = 1.0 / control_hz
        self._progress = progress
        self._abort = asyncio.Event()
        self._abort_reason: str | None = None
        self._abort_failsafe: str | None = None
        self._airborne = False

    def request_abort(self, reason: str = "operator abort", failsafe: str | None = None) -> None:
        """Interrupt the current step immediately (mid-step). Soft: commands the
        failsafe but does NOT trip the kill-switch, so a chat session can keep
        flying afterwards. Use the kill-switch for a hard emergency stop.

        ``failsafe`` overrides the commanded action (hold|land|rtl) for this
        abort only; None keeps the configured killswitch_action."""
        self._abort_reason = reason
        self._abort_failsafe = failsafe
        self._abort.set()

    async def execute(self, plan: MissionPlan, state: DroneState) -> MissionPlan:
        """Run an approved plan. Caller must have approved it; preflight is
        re-checked here as a last gate before arming."""
        if plan.status != PlanStatus.APPROVED:
            raise ValueError(f"plan must be APPROVED before execution, is {plan.status}")

        self._abort.clear()  # fresh run (REPL reuses one executor across commands)
        self._abort_reason = None
        self._abort_failsafe = None
        pre = self.kernel.preflight(state, self.killswitch)
        if not pre.ok:
            plan.status = PlanStatus.REJECTED
            plan.rejection_reason = "preflight: " + "; ".join(pre.reasons)
            await self._emit({"event": "preflight_failed", "reasons": pre.reasons})
            return plan

        plan.status = PlanStatus.EXECUTING
        await self._emit({"event": "plan_start", "plan_id": plan.id})
        cursor = Cursor(state.lat, state.lon, state.alt_m, state.heading_deg)

        try:
            for i, step in enumerate(plan.steps):
                self._guard()  # abort/kill check between steps
                step.status = StepStatus.EXECUTING
                await self._emit({"event": "step_start", "index": i, "action": step.action})
                resolved = resolve_step(cursor, step.action, step.params)
                cursor = resolved.new_cursor
                await self._run_step(resolved)
                step.status = StepStatus.COMPLETED
                snap = await self.backend.get_state()
                step.telemetry_snapshot = snap
                await self._emit({"event": "step_done", "index": i, "action": step.action,
                                  "alt_m": snap.alt_m, "lat": snap.lat, "lon": snap.lon,
                                  "heading_deg": snap.heading_deg})
        except ExecutionError as e:
            await self._fail(plan, plan.steps, str(e), e.failsafe)
            return plan
        except Exception as e:  # unexpected -> safest failsafe
            await self._fail(plan, plan.steps, f"unexpected: {e}", "hold")
            return plan

        plan.status = PlanStatus.COMPLETED
        await self._emit({"event": "plan_done", "plan_id": plan.id})
        return plan

    # -- step dispatch -----------------------------------------------------

    async def _run_step(self, resolved: ResolvedStep) -> None:
        if resolved.kind is StepKind.WAYPOINTS:
            await self._ensure_airborne(resolved.waypoints[0])
            for wp in resolved.waypoints:
                await self._goto_waypoint(wp)
        elif resolved.kind is StepKind.HOVER:
            await self._hover(resolved.dwell_s)
        elif resolved.kind is StepKind.LAND:
            await self.backend.land()
            self._airborne = False
        elif resolved.kind is StepKind.RTL:
            await self.backend.rtl()
            self._airborne = False

    async def _ensure_airborne(self, first_wp: Waypoint) -> None:
        """Engage offboard. The first waypoint is streamed as the setpoint BEFORE
        engaging, because PX4 requires a valid setpoint stream before it will
        accept arming + OFFBOARD (see ROS2Backend.start_offboard)."""
        if self._airborne:
            return
        h = self.kernel.clamp_horizontal_speed(first_wp.speed_m_s)
        v = self.kernel.clamp_vertical_speed(None)
        yaw = self.kernel.limits.max_heading_rate_deg_s
        await self.backend.set_target(first_wp, h, v, yaw)
        await self.backend.start_offboard()
        self._airborne = True

    async def _goto_waypoint(self, wp: Waypoint) -> None:
        h = self.kernel.clamp_horizontal_speed(wp.speed_m_s)
        v = self.kernel.clamp_vertical_speed(None)
        yaw = self.kernel.limits.max_heading_rate_deg_s
        await self.backend.set_target(wp, h, v, yaw)

        deadline = time.monotonic() + self.kernel.limits.arrival_timeout_s
        cyl = None
        while True:
            self._guard()
            state = await self.backend.get_state()
            if cyl is None:
                cyl = self.kernel.cylinder(state)
            if self.kernel.converged(state, wp):
                return
            if cyl.horizontal_distance_m(state.lat, state.lon) > cyl.max_radius_m:
                raise GeofenceBreach(
                    f"drifted {cyl.horizontal_distance_m(state.lat, state.lon):.0f} m from home",
                    self.kernel.limits.on_geofence_breach)
            if time.monotonic() > deadline:
                raise ConvergenceTimeout(
                    f"waypoint not reached in {self.kernel.limits.arrival_timeout_s:.0f}s",
                    self.kernel.limits.on_convergence_timeout)
            await asyncio.sleep(self._poll)

    async def _hover(self, dwell_s: float) -> None:
        await self.backend.hold()
        deadline = time.monotonic() + dwell_s
        while time.monotonic() < deadline:
            self._guard()
            await asyncio.sleep(self._poll)

    # -- guards / failure --------------------------------------------------

    def _guard(self) -> None:
        if self.killswitch.is_tripped():
            raise AbortRequested(
                f"kill-switch: {self.killswitch.reason}", self.kernel.limits.killswitch_action)
        if self._abort.is_set():
            raise AbortRequested(self._abort_reason or "abort requested",
                                 self._abort_failsafe or self.kernel.limits.killswitch_action)

    async def _fail(self, plan: MissionPlan, steps, message: str, failsafe: str) -> None:
        for s in steps:
            if s.status == StepStatus.EXECUTING:
                s.status = StepStatus.ABORTED
        plan.status = PlanStatus.ABORTED
        plan.rejection_reason = message
        await self._emit({"event": "abort", "reason": message, "failsafe": failsafe})
        try:
            await self.backend.emergency_stop(failsafe)
        finally:
            self._airborne = False

    async def _emit(self, event: dict) -> None:
        if self._progress is None:
            return
        result = self._progress(event)
        if asyncio.iscoroutine(result):
            await result
