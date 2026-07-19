# autodrone

Text-to-autonomous-drone navigation. Type an instruction in plain English; a
local LLM (Gemma via Ollama) turns it into a validated mission of maneuvers and
flight patterns; a single **Safety Kernel** gates every step; PX4 flies it over
ROS 2. Validated in the in-process simulator and on PX4 SITL (Gazebo + QGC);
designed to be safe by construction on real hardware.

```
autodrone "take off to 10 m, fly a 15 m agriculture pattern, then land"
```

## Why the safety emphasis

A drone executing LLM-generated commands must never be trusted blindly. Every
mission passes through three enforcement points, all reading **one config**
(`configs/safety.yaml`) so plan-time and run-time limits can never drift apart:

| Gate | When | Checks |
|------|------|--------|
| **Preflight** | before arming | battery, GPS/EKF health, home set, kill-switch armed |
| **Plan validation** | after planning, before approval | every expanded waypoint inside the geofence cylinder, altitude band, path length, waypoint count, parameter bounds |
| **Run-time** | every control tick (10 Hz) | speed/heading-rate caps (= Auterion `GotoControlLimits`); wait-for-convergence (position **and** velocity **and** heading within threshold, = Auterion `LocalPositionAssessor`); mid-step abort; geofence-drift + arrival-timeout failsafes |

Plus a **mandatory human approval** step (the operator sees the planned path
before anything arms) and a **kill-switch** that trips to LAND/HOLD mid-step from
any thread (software now; RC/GPIO hooks ready).

The control discipline per waypoint is Auterion's verti-clean loop:
`set_target → stream → wait until converged → next`. The executor never advances
early and never streams an un-clamped setpoint.

## Architecture

Each layer is independently testable; the pure core has no ROS/PX4 dependency.

```
geo            spherical geometry (haversine, projection, angle wrap)
models         Waypoint, DroneState, MissionStep, MissionPlan
patterns/      pure generators -> waypoints (geometric outlines, coverage paths)
safety/        the Safety Kernel: limits, geofence, killswitch, gates
actions        maneuver vocabulary + forward-simulation semantics
planner/       Gemma/Ollama -> JSON -> parse -> validate -> (retry) -> MissionPlan
backends/      DroneBackend ABC | SimBackend (offline) | ROS2Backend (px4_msgs)
executor       runs an approved plan under the kernel's run-time gates
cli            text -> plan -> approval -> flight
```

Data flow: `text → planner(LLM) → forward-sim to waypoints → Safety Kernel
validate → operator approves → executor (per-waypoint gated streaming) → PX4`.

## Maneuvers & patterns

**Maneuvers:** `takeoff(alt_m)`, `land`, `rtl`, `move(direction, distance_m)`
(forward/backward/left/right/up/down), `turn(degrees)` (+ = right), `goto(lat,
lon, alt_m)`, `hover(duration_s)`.

**Patterns** (the `pattern` action, centred on the drone, heading-aligned):
- `circle`, `square`, `rectangle`, `polygon` — fly the perimeter.
- `area_coverage` — boustrophedon coverage of a length×width rectangle (generic
  "cleaning"/survey sweep).
- `agri_coverage` — cover a circular field of given `radius_m`
  (`mode: boustrophedon | concentric | spiral`). Spacing follows the agronomy
  rule `swath_width × (1 − overlap)`.
- `field_coverage` — parallel-swath coverage of an **arbitrary field polygon**
  (`[[lat, lon], ...]`, world-anchored). Lanes follow `angle_deg` (default:
  the field's longest edge) inside a `headland_m` turn margin (default: one
  swath). Waypoints are tagged `coverage`/`turn` — the future spray on/off hook.

Patterns expand to **absolute GPS** waypoints so heading/position error can't
accumulate across a long mission.

## Field coverage (agriculture)

Click-to-fly for non-pilots, v1 = **dry run** (route only, no spray payload).
In the web dashboard: click a field on the map → its boundary auto-populates
from local [fiboa](https://fiboa.org/) data (or draw one) → tune swath/angle/
speed/altitude/headland → the coverage route previews live → approve → the
drone flies it in sim/SITL. Same Safety Kernel gates and human-approval flow
as chat missions; no LLM in this path.

```bash
pip install -e ".[fields]"                    # shapely + pyarrow + pyproj
./venv/bin/python scripts/fetch_fields.py     # NRW, Germany field boundaries
autodrone --web --backend sim \
  --home-lat 51.0 --home-lon 6.8              # somewhere with field data
```

Drawn/edited fields are stored in SQLite under `data/fields/`; editing a
public field saves a shadowing copy, never the original. Everything works
without the parquet download — you just draw fields yourself.

## Install

```bash
python3 -m venv venv && source venv/bin/activate
pip install -e ".[dev]"          # pure core + tests
pip install -e ".[llm]"          # + Ollama client (local Gemma)
# ROS 2 (rclpy) and px4_msgs come from a sourced ROS 2 + PX4 workspace, not pip.
ollama pull gemma4               # default tag gemma4:e4b (4B edge model); override with --model
```

## Run

**Offline (no ROS, in-process sim):**
```bash
autodrone "take off to 8 m, fly a 12 m circle, then land" --backend sim
autodrone "agriculture pattern radius 15 m at 10 m, then return to launch" --yes
```

**PX4 SITL + Gazebo + QGroundControl:**

auto_drone ships its own ROS2 message workspace (`ros2_ws/`, a standalone copy of
px4_msgs) so it doesn't depend on any other project. One-time setup:
```bash
./venv/bin/pip install -e ".[ros2]"   # adds numpy (px4_msgs' Python modules need it)
scripts/build_ros2.sh                  # colcon-builds ros2_ws/px4_msgs (a few minutes)
```
Then, with SITL + agent running:
```bash
# 1. PX4 SITL (Gazebo)
cd ~/PX4-Autopilot && make px4_sitl gz_x500
# 2. micro-XRCE-DDS agent (PX4 <-> ROS 2)
MicroXRCEAgent udp4 -p 8888
# 3. (optional) QGroundControl for the map/telemetry view
./QGroundControl.AppImage
# 4. fly -- fly.sh sources ROS2 + px4_msgs + the venv for you:
scripts/fly.sh "take off 10 m, fly a 12 m circle, land"   # one-shot
scripts/fly.sh                                            # interactive chat
```
`fly.sh` uses auto_drone's own `ros2_ws/install` if built, else falls back to an
existing Vimanix px4_msgs build. The venv's Python must match the ROS distro's
(Humble = 3.10).

The same command runs on a real PX4 vehicle — only the geofence/limits in
`configs/safety.yaml` change. Defaults are deliberately small (100 m radius,
30 m ceiling, 3 m/s); widen only after SITL validation.

## Web dashboard

A browser UI over the same stack: mission chat, Leaflet map (commanded-path
preview + geofence + flown path), live telemetry, event log, and an
always-visible KILL button. The web layer adds no control paths around the
Safety Kernel — `POST /api/execute/{plan_id}` *is* the human-approval gate.

```bash
pip install -e ".[web]"                       # fastapi + uvicorn
cd frontend && npm install && npm run build   # one-time; serves from frontend/dist
autodrone --web --backend sim                 # http://127.0.0.1:8000
autodrone --web --backend ros2                # PX4 (SITL or real), via scripts/env.sh
```

Frontend dev mode: `cd frontend && npm run dev` (Vite on :5173, proxies to :8000).
`--tile-url` points the map at a local tile server for offline field use.

Safety behaviour specific to the dashboard (`configs/safety.yaml` → `failsafe:`):
a running mission is **not** tied to any browser connection, but if **zero**
clients are connected for `client_loss_timeout_s` (default 10 s) mid-mission,
the mission aborts with the `on_client_loss` failsafe (default `hold`). The
KILL button trips the software kill-switch and commands `killswitch_action`
immediately, mission or not; reset is only accepted on the ground (disarmed).

## Safety config

All limits live in `configs/safety.yaml` and load into the frozen
`SafetyLimits`. The ROS2 backend maps the speed caps straight onto the px4_msgs
`GotoSetpoint` (`max_horizontal_speed` / `max_vertical_speed` /
`max_heading_rate`) — the firmware-level Auterion `GotoControlLimits`.

## Tests

```bash
pytest -q          # 61 tests: geometry, patterns, safety gates, planner, executor (sim), CLI, web API
```

The executor tests fly full missions (takeoff→pattern→land, mid-step abort →
failsafe land, preflight block) against the SimBackend with no hardware.

## Status / roadmap

Shipped: maneuvers + geometric/agri/coverage patterns + the full Safety Kernel,
validated end-to-end in sim. **Deferred** (designed for, not yet built):
perception → action (detect fire / a red car → *propose a maneuver → operator
approves → act* through the same kernel). Also future: polygon geofence, real
vertical-surface cleaning (sprayer/state machine), a ROS2 colcon package wrapper.
