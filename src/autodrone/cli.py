"""autodrone CLI: natural language -> planned mission -> approval -> flight.

Two modes:
  * one-shot:   autodrone "take off to 10 m, fly a 12 m circle, then land"
  * chat REPL:  autodrone            (no prompt -> interactive session)

In the REPL the backend connection, drone state, and conversation memory persist
across commands, so "take off to 10 m" then "now turn left 90" then "fly a square"
all build on each other -- the drone stays armed/flying between turns.

Defaults to the in-process SimBackend (headless -- nothing renders, but state
updates and prints). Use --backend ros2 to fly PX4 (SITL+Gazebo+QGC or real),
which is where you actually see the drone move.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from autodrone.executor import MissionExecutor
from autodrone.geo import haversine_distance
from autodrone.models import DroneState, MissionPlan, PlanStatus
from autodrone.planner.llm import OllamaClient
from autodrone.planner.planner import MissionPlanner
from autodrone.safety.kernel import SafetyKernel
from autodrone.safety.killswitch import SoftwareKillSwitch
from autodrone.safety.limits import SafetyLimits


def _make_backend(name: str, home: tuple[float, float]):
    if name == "sim":
        from autodrone.backends.sim_backend import SimBackend
        return SimBackend(home[0], home[1], time_scale=4.0)
    if name == "ros2":
        from autodrone.backends.ros2_backend import ROS2Backend
        return ROS2Backend()
    raise SystemExit(f"unknown backend {name!r}")


def _state_bar(s: DroneState) -> str:
    armed = "ARMED" if s.armed else "disarmed"
    return (f"[{s.mode}/{armed}] alt={s.alt_m:5.1f}m  batt={s.battery_pct:3.0f}%  "
            f"lat={s.lat:.6f} lon={s.lon:.6f} hdg={s.heading_deg:3.0f}deg")


def _fmt(params: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in params.items() if v is not None)


def _print_plan(plan: MissionPlan, home: tuple[float, float]) -> None:
    print(f"\nPlan {plan.id} -- {len(plan.steps)} steps:")
    for i, s in enumerate(plan.steps):
        desc = f"  {s.description}" if s.description else ""
        print(f"  {i}. {s.action}({_fmt(s.params)}){desc}")
    wps = plan.expanded_waypoints
    if wps:
        max_d = max(haversine_distance(home[0], home[1], w.lat, w.lon) for w in wps)
        alts = [w.alt_m for w in wps]
        print(f"  -> {len(wps)} waypoints, max {max_d:.0f} m from home, "
              f"alt {min(alts):.0f}-{max(alts):.0f} m")


def _progress(event: dict) -> None:
    e = event.get("event")
    if e == "step_start":
        print(f"  -> {event['action']} ...", flush=True)
    elif e == "step_done":
        print(f"     done  alt={event['alt_m']:.1f}m "
              f"lat={event['lat']:.6f} lon={event['lon']:.6f} hdg={event['heading_deg']:.0f}deg",
              flush=True)
    elif e == "abort":
        print(f"  !! ABORT: {event['reason']} (failsafe: {event['failsafe']})", flush=True)
    elif e == "preflight_failed":
        print(f"  !! preflight failed: {', '.join(event['reasons'])}", flush=True)


def _approved(plan: MissionPlan, auto_yes: bool, kernel: SafetyKernel) -> bool:
    if not kernel.approval_required or auto_yes:
        plan.status = PlanStatus.APPROVED
        return True
    try:
        ans = input("Approve and fly? [y/N] ").strip().lower()
    except EOFError:
        return False
    if ans == "y":
        plan.status = PlanStatus.APPROVED
        return True
    print("Declined.")
    return False


async def _plan_and_fly(prompt, planner, executor, backend, kernel, home, auto_yes) -> None:
    state = await backend.get_state()
    print(f"Planning: {prompt!r}")
    result = planner.plan(prompt, state)
    if not result.ok:
        print("Plan rejected:")
        for r in result.errors:
            print(f"  - {r}")
        return
    _print_plan(result.plan, home)
    if not _approved(result.plan, auto_yes, kernel):
        return
    print("Executing (Ctrl-C to abort this command)...")
    try:
        await executor.execute(result.plan, state)
    except KeyboardInterrupt:
        executor.request_abort("ctrl-c")
        await asyncio.sleep(1.0)
    print(f"Status: {result.plan.status.value}"
          + (f" -- {result.plan.rejection_reason}" if result.plan.rejection_reason else ""))
    planner.add_execution_feedback(result.plan)


HELP = """commands:
  <instruction>   plan + fly a natural-language command
  /state          re-print the live drone state
  /clear          clear conversation memory
  /history        show conversation length
  /help           this help
  quit | exit | q stop (does not auto-land; use a 'land' command first)"""


async def _repl(planner, executor, backend, kernel, home, auto_yes) -> int:
    print("autodrone chat -- type an instruction, or /help. Ctrl-C aborts a running command.\n")
    while True:
        try:
            state = await backend.get_state()
            print(_state_bar(state))
            line = input(">> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not line:
            continue
        low = line.lower()
        if low in ("quit", "exit", "q"):
            break
        if low == "/help":
            print(HELP); continue
        if low == "/state":
            continue
        if low == "/clear":
            planner.clear_history(); print("memory cleared"); continue
        if low == "/history":
            print(f"history: {planner.history_length} messages"); continue
        await _plan_and_fly(line, planner, executor, backend, kernel, home, auto_yes)
    return 0


def _run_web(args: argparse.Namespace) -> None:
    """Web dashboard mode: FastAPI + frontend instead of the terminal REPL.
    uvicorn owns the event loop; the backend connects in the app's lifespan so
    every asyncio task lives on the serving loop."""
    import uvicorn

    from autodrone.web.app import DEFAULT_TILE_URL, create_app

    limits = SafetyLimits.from_yaml(args.safety_config)
    backend = _make_backend(args.backend, (args.home_lat, args.home_lon))
    field_store = None
    if args.fields_data:
        from pathlib import Path

        from autodrone.fields.store import FieldStore
        data_dir = Path(args.fields_data)
        field_store = FieldStore(data_dir / "fields.db", parquet_dir=data_dir)
    app = create_app(
        backend=backend,
        limits=limits,
        llm=OllamaClient(model=args.model),
        tile_url=args.tile_url or DEFAULT_TILE_URL,
        connect_backend=True,
        max_retries=args.retries,
        field_store=field_store,
    )
    print(f"autodrone dashboard: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


async def _run(args: argparse.Namespace) -> int:
    limits = SafetyLimits.from_yaml(args.safety_config)
    kernel = SafetyKernel(limits)
    killswitch = SoftwareKillSwitch()
    killswitch.arm()

    backend = _make_backend(args.backend, (args.home_lat, args.home_lon))
    await backend.connect()
    state = await backend.get_state()
    home = (state.home_lat or state.lat, state.home_lon or state.lon)

    planner = MissionPlanner(OllamaClient(model=args.model), kernel, max_retries=args.retries)
    executor = MissionExecutor(backend, kernel, killswitch, progress=_progress)

    if args.prompt:
        await _plan_and_fly(args.prompt, planner, executor, backend, kernel, home, args.yes)
        return 0
    return await _repl(planner, executor, backend, kernel, home, args.yes)


def main() -> None:
    p = argparse.ArgumentParser(description="Text-to-autonomous-drone navigation.")
    p.add_argument("prompt", nargs="?", help="mission instruction; omit for interactive chat")
    p.add_argument("--backend", choices=["sim", "ros2"], default="sim")
    p.add_argument("--model", default="gemma4:e4b", help="Ollama model (Gemma 4 by default)")
    p.add_argument("--home-lat", type=float, default=47.397742, help="sim home latitude")
    p.add_argument("--home-lon", type=float, default=8.545594, help="sim home longitude")
    p.add_argument("--safety-config", default=None, help="path to safety.yaml override")
    p.add_argument("--retries", type=int, default=2)
    p.add_argument("--yes", action="store_true", help="skip interactive approval (demo)")
    p.add_argument("--web", action="store_true",
                   help="serve the web dashboard instead of the terminal REPL")
    p.add_argument("--host", default="127.0.0.1", help="dashboard bind address")
    p.add_argument("--port", type=int, default=8000, help="dashboard port")
    p.add_argument("--tile-url", default=None,
                   help="Leaflet tile URL template (default: online OpenStreetMap; "
                        "point at a local tile server for offline field use)")
    p.add_argument("--fields-data", default=None,
                   help="directory with field-boundary data (fields.db + fiboa "
                        "*.parquet from scripts/fetch_fields.py); default: data/fields")
    args = p.parse_args()
    if args.web:
        try:
            _run_web(args)
        except KeyboardInterrupt:
            print("\ninterrupted")
        return
    try:
        sys.exit(asyncio.run(_run(args)))
    except KeyboardInterrupt:
        print("\ninterrupted")
        sys.exit(130)


if __name__ == "__main__":
    main()
