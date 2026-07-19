"""FastAPI web dashboard -- chat planning, map preview, telemetry, kill.

A thin shell over the existing stack; the SafetyKernel stays the sole authority
and the web layer adds no control paths around it:

    POST /api/plan             text -> MissionPlanner -> DRAFT plan + waypoints
    POST /api/execute/{id}     THE human-approval gate (replaces CLI input());
                               re-validates against live state, then runs the
                               MissionExecutor as an independent asyncio task
    POST /api/abort            soft abort (executor failsafe path)
    POST /api/kill             SoftwareKillSwitch.trip() + immediate failsafe
    WS   /ws                   telemetry @5 Hz + executor progress events

Execution is deliberately NOT tied to any WebSocket's lifetime: a dropped
browser tab never changes flight state by itself. The inverse guard is the
deadman monitor -- zero clients for client_loss_timeout_s during a mission
aborts with the on_client_loss failsafe (safety.yaml).
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from autodrone.actions import Cursor, resolve_step
from autodrone.backends.base import DroneBackend
from autodrone.executor import MissionExecutor
from autodrone.geo import haversine_distance
from autodrone.models import DroneState, MissionPlan, MissionStep, PlanStatus
from autodrone.planner.llm import LLMClient
from autodrone.planner.planner import MissionPlanner
from autodrone.planner.validator import validate_plan
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.killswitch import SoftwareKillSwitch
from autodrone.safety.limits import SafetyLimits

log = logging.getLogger("autodrone.web")

DEFAULT_TILE_URL = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
TELEMETRY_HZ = 5.0
DEADMAN_POLL_S = 0.25
EVENT_HISTORY_MAX = 200
FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


class PlanRequest(BaseModel):
    prompt: str


class TakeoffRequest(BaseModel):
    alt_m: float = 10.0


def _plan_json(plan: MissionPlan, state: DroneState) -> dict:
    """Serialize a validated plan for the UI. ``wp_count`` per step lets the map
    split the planned polyline into completed/remaining during execution."""
    wp_counts = []
    cursor = Cursor(state.lat, state.lon, state.alt_m, state.heading_deg)
    for step in plan.steps:  # params already validated+normalized by expand_plan
        resolved = resolve_step(cursor, step.action, step.params)
        cursor = resolved.new_cursor
        wp_counts.append(len(resolved.waypoints))

    wps = [{"lat": w.lat, "lon": w.lon, "alt_m": w.alt_m, "heading_deg": w.heading_deg,
            "tag": w.tag}
           for w in plan.expanded_waypoints]
    summary: dict = {"waypoints": len(wps)}
    if wps:
        alts = [w["alt_m"] for w in wps]
        home = (state.home_lat if state.home_lat is not None else state.lat,
                state.home_lon if state.home_lon is not None else state.lon)
        summary.update(
            alt_min_m=min(alts), alt_max_m=max(alts),
            max_dist_m=max(haversine_distance(home[0], home[1], w["lat"], w["lon"])
                           for w in wps))
    return {
        "plan_id": plan.id,
        "prompt": plan.original_prompt,
        "status": plan.status.value,
        "steps": [{"id": s.id, "action": s.action, "params": s.params,
                   "description": s.description, "status": s.status.value,
                   "wp_count": wp_counts[i]} for i, s in enumerate(plan.steps)],
        "waypoints": wps,
        "summary": summary,
    }


class Dashboard:
    """Shared state + background loops. One instance per app, one drone."""

    def __init__(self, backend: DroneBackend, kernel: SafetyKernel,
                 killswitch: SoftwareKillSwitch, planner: MissionPlanner,
                 *, control_hz: float = 10.0) -> None:
        self.backend = backend
        self.kernel = kernel
        self.killswitch = killswitch
        self.planner = planner
        self.executor = MissionExecutor(backend, kernel, killswitch,
                                        control_hz=control_hz, progress=self._on_progress)
        self.pending: dict[str, MissionPlan] = {}
        self.active: MissionPlan | None = None
        self.active_json: dict | None = None
        self.mission_task: asyncio.Task | None = None
        self.manual_task: asyncio.Task | None = None  # operator land/rtl outside missions
        self.clients: set[WebSocket] = set()
        self.events: list[dict] = []
        self._plan_lock = asyncio.Lock()
        self._clientless_since: float | None = None
        self._deadman_fired = False

    @property
    def mission_running(self) -> bool:
        return self.mission_task is not None and not self.mission_task.done()

    def mission_status(self) -> dict:
        plan_json = self.active_json
        if plan_json is not None and self.active is not None:
            # refresh mutable statuses from the live plan object
            plan_json = dict(plan_json, status=self.active.status.value,
                             steps=[dict(sj, status=s.status.value)
                                    for sj, s in zip(plan_json["steps"], self.active.steps)])
        return {"running": self.mission_running, "plan": plan_json}

    # -- broadcast -----------------------------------------------------------

    async def broadcast(self, msg: dict) -> None:
        for ws in list(self.clients):
            try:
                await ws.send_json(msg)
            except Exception:
                self.clients.discard(ws)

    async def _on_progress(self, event: dict) -> None:
        entry = {"ts": time.time(), **event}
        self.events.append(entry)
        del self.events[:-EVENT_HISTORY_MAX]
        await self.broadcast({"type": "mission", "event": entry})

    # -- background loops ------------------------------------------------------

    async def telemetry_loop(self) -> None:
        while True:
            try:
                state = await self.backend.get_state()
                await self.broadcast({"type": "telemetry", "state": asdict(state)})
            except Exception:
                log.exception("telemetry loop")
            await asyncio.sleep(1.0 / TELEMETRY_HZ)

    async def deadman_loop(self) -> None:
        """Failsafe when every dashboard client is gone mid-mission (design
        decision: operator visibility is required while the web app is flying)."""
        timeout = self.kernel.limits.client_loss_timeout_s
        while True:
            await asyncio.sleep(DEADMAN_POLL_S)
            if not self.mission_running or self.clients:
                self._clientless_since = None
                self._deadman_fired = False
                continue
            now = time.monotonic()
            if self._clientless_since is None:
                self._clientless_since = now
            elif not self._deadman_fired and now - self._clientless_since >= timeout:
                self._deadman_fired = True
                log.warning("deadman: no client for %.1fs, aborting mission", timeout)
                self.executor.request_abort(
                    f"deadman: no dashboard client for {timeout:.0f}s",
                    failsafe=self.kernel.limits.on_client_loss)

    async def run_mission(self, plan: MissionPlan, state: DroneState) -> None:
        try:
            await self.executor.execute(plan, state)
        except Exception:
            log.exception("mission task crashed")
        finally:
            self.planner.add_execution_feedback(plan)


def create_app(*, backend: DroneBackend, limits: SafetyLimits, llm: LLMClient,
               tile_url: str = DEFAULT_TILE_URL, control_hz: float = 10.0,
               connect_backend: bool = False, max_retries: int = 2,
               field_store=None) -> FastAPI:
    kernel = SafetyKernel(limits)
    killswitch = SoftwareKillSwitch()
    killswitch.arm()
    planner = MissionPlanner(llm, kernel, max_retries=max_retries)
    dash = Dashboard(backend, kernel, killswitch, planner, control_hz=control_hz)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if connect_backend:
            await backend.connect()
        tasks = [asyncio.create_task(dash.telemetry_loop()),
                 asyncio.create_task(dash.deadman_loop())]
        yield
        if dash.mission_running:
            # never strand a flying mission on shutdown
            dash.executor.request_abort("server shutdown",
                                        failsafe=limits.on_client_loss)
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(dash.mission_task, timeout=60)
        for t in tasks:
            t.cancel()

    app = FastAPI(title="autodrone dashboard", lifespan=lifespan)
    app.state.dash = dash  # exposed for tests
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["*"], allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/api/state")
    async def get_state() -> dict:
        return asdict(await backend.get_state())

    @app.get("/api/config")
    async def get_config() -> dict:
        return {
            "tile_url": tile_url,
            "geofence": {"max_radius_from_home_m": limits.max_radius_from_home_m,
                         "min_altitude_m": limits.min_altitude_m,
                         "max_altitude_m": limits.max_altitude_m},
            "deadman_s": limits.client_loss_timeout_s,
            "on_client_loss": limits.on_client_loss,
            "killswitch_action": limits.killswitch_action,
            "approval_required": limits.require_human_approval,
        }

    @app.get("/api/mission")
    async def get_mission() -> dict:
        return {**dash.mission_status(), "events": dash.events,
                "killswitch_tripped": killswitch.is_tripped(),
                "killswitch_reason": killswitch.reason}

    @app.post("/api/plan")
    async def plan(req: PlanRequest) -> dict:
        prompt = req.prompt.strip()
        if not prompt:
            raise HTTPException(422, "empty prompt")
        async with dash._plan_lock:  # planner history is not concurrency-safe
            state = await backend.get_state()
            result = await asyncio.to_thread(planner.plan, prompt, state)
        if not result.ok or result.plan is None:
            return {"ok": False, "errors": result.errors}
        dash.pending[result.plan.id] = result.plan
        return {"ok": True, "plan": _plan_json(result.plan, state),
                "can_execute": not dash.mission_running}

    @app.post("/api/execute/{plan_id}")
    async def execute(plan_id: str) -> dict:
        plan = dash.pending.get(plan_id)
        if plan is None:
            raise HTTPException(404, f"unknown plan {plan_id!r}")
        if dash.mission_running:
            raise HTTPException(409, "a mission is already executing")
        if killswitch.is_tripped():
            raise HTTPException(409, f"kill-switch tripped: {killswitch.reason}")

        # The drone may have moved since planning -- re-expand + re-gate from
        # the live state before this plan is allowed to fly.
        state = await backend.get_state()
        errors = validate_plan(plan, state, kernel)
        if errors:
            dash.pending.pop(plan_id, None)
            raise HTTPException(409, "plan no longer valid: " + "; ".join(errors))

        plan.status = PlanStatus.APPROVED  # this endpoint IS the approval gate
        dash.pending.pop(plan_id, None)
        dash.active = plan
        dash.active_json = _plan_json(plan, state)
        dash.mission_task = asyncio.create_task(dash.run_mission(plan, state))
        return {"ok": True, "plan_id": plan_id, "plan": dash.active_json}

    @app.post("/api/reject/{plan_id}")
    async def reject(plan_id: str) -> dict:
        plan = dash.pending.pop(plan_id, None)
        if plan is None:
            raise HTTPException(404, f"unknown plan {plan_id!r}")
        plan.status = PlanStatus.REJECTED
        return {"ok": True}

    @app.post("/api/abort")
    async def abort() -> dict:
        if not dash.mission_running:
            raise HTTPException(409, "no mission executing")
        dash.executor.request_abort("operator abort (web)")
        return {"ok": True}

    @app.post("/api/takeoff")
    async def takeoff_now(req: TakeoffRequest) -> dict:
        """Operator takeoff button. Unlike land/rtl (recovery actions), takeoff
        INITIATES flight, so it runs as a real one-step mission through the
        executor: param validation, kernel gates, preflight checks, and the
        run-time guard all apply. The confirmed button click is the approval."""
        if dash.mission_running:
            raise HTTPException(409, "a mission is already executing")
        if killswitch.is_tripped():
            raise HTTPException(409, f"kill-switch tripped: {killswitch.reason}")

        plan = MissionPlan(original_prompt="takeoff (web button)")
        plan.steps = [MissionStep("takeoff", {"alt_m": req.alt_m},
                                  description=f"climb to {req.alt_m:.0f} m")]
        state = await backend.get_state()
        errors = validate_plan(plan, state, kernel)
        if errors:
            raise HTTPException(422, "; ".join(errors))

        plan.status = PlanStatus.APPROVED
        dash.active = plan
        dash.active_json = _plan_json(plan, state)
        dash.mission_task = asyncio.create_task(dash.run_mission(plan, state))
        return {"ok": True, "plan_id": plan.id}

    @app.post("/api/land")
    async def land_now() -> dict:
        """Operator 'land here'. Mid-mission it rides the abort/failsafe path
        (next control tick); otherwise the backend is commanded directly."""
        if dash.mission_running:
            dash.executor.request_abort("operator land (web)", failsafe="land")
        else:
            dash.manual_task = asyncio.create_task(backend.land())
        return {"ok": True}

    @app.post("/api/rtl")
    async def rtl_now() -> dict:
        """Operator 'return home'. Same dual path as /api/land."""
        if dash.mission_running:
            dash.executor.request_abort("operator RTL (web)", failsafe="rtl")
        else:
            dash.manual_task = asyncio.create_task(backend.rtl())
        return {"ok": True}

    @app.post("/api/kill")
    async def kill() -> dict:
        killswitch.trip("web kill button")
        # A running mission's guard commands the failsafe within one tick; if
        # nothing is executing (e.g. holding after a plan), command it directly.
        if not dash.mission_running:
            await backend.emergency_stop(limits.killswitch_action)
        return {"ok": True, "action": limits.killswitch_action}

    @app.post("/api/kill/reset")
    async def kill_reset() -> dict:
        state = await backend.get_state()
        if state.armed:
            raise HTTPException(409, "refusing to reset kill-switch while armed")
        killswitch.reset()
        killswitch.arm()
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket) -> None:
        await websocket.accept()
        dash.clients.add(websocket)
        try:
            state = await backend.get_state()
            await websocket.send_json({"type": "hello", "state": asdict(state),
                                       "mission": dash.mission_status(),
                                       "events": dash.events})
            while True:
                await websocket.receive_text()  # client keepalive pings; ignored
        except WebSocketDisconnect:
            pass
        finally:
            dash.clients.discard(websocket)

    # Field-coverage routes (agriculture module). Default store lives under
    # <repo>/data/fields; missing public data degrades to drawn-fields-only.
    from autodrone.fields.store import FieldStore
    from autodrone.web.fields_api import register_field_routes
    if field_store is None:
        data_dir = Path(__file__).resolve().parents[3] / "data" / "fields"
        field_store = FieldStore(data_dir / "fields.db", parquet_dir=data_dir)
    register_field_routes(app, dash=dash, kernel=kernel, backend=backend,
                          store=field_store, plan_json=_plan_json)

    if (FRONTEND_DIST / "index.html").exists():
        app.mount("/", StaticFiles(directory=FRONTEND_DIST, html=True), name="frontend")

    return app
