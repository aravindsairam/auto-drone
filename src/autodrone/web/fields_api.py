"""Field-coverage REST routes: lookup/save/edit polygons, plan coverage runs.

Deterministic missions -- no LLM anywhere in this path. A field plan is built
directly as [takeoff -> field_coverage pattern -> rtl], then flows through the
SAME pipeline as chat plans: validate_plan (parameter + Safety Kernel gates) ->
dash.pending -> the existing /api/execute/{id} human-approval endpoint.

    GET  /api/fields/lookup?lat&lon   field containing the point, or 404
    GET  /api/fields                  saved user fields
    POST /api/fields                  save a drawn field
    PUT  /api/fields/{id}             edit (public fields -> shadowing copy)
    POST /api/fields/{id}/plan        coverage params -> pending plan + stats
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field as PydField

from autodrone.fields.store import FieldStore, ring_area_ha
from autodrone.geo import haversine_distance
from autodrone.models import MissionPlan, MissionStep
from autodrone.planner.validator import validate_plan

FIELD_PROMPT_PREFIX = "field:"  # marks deterministic field plans in dash.pending


class FieldIn(BaseModel):
    name: str = PydField(min_length=1, max_length=80)
    polygon: list[list[float]] = PydField(min_length=3)


class FieldPatch(BaseModel):
    name: str | None = None
    polygon: list[list[float]] | None = None


class CoverageParams(BaseModel):
    """Ag-honest defaults: 7 m swath, 10% overlap, 5 m/s (typical spraying)."""
    swath_width_m: float = PydField(default=7.0, ge=0.5, le=50.0)
    overlap: float = PydField(default=0.1, ge=0.0, lt=0.9)
    angle_deg: float | None = PydField(default=None, ge=-360.0, le=360.0)
    speed_m_s: float = PydField(default=5.0, ge=0.5, le=20.0)
    alt_m: float = PydField(default=10.0, ge=1.0, le=120.0)
    headland_m: float | None = PydField(default=None, ge=0.0, le=100.0)


def _validate_polygon(polygon: list[list[float]]) -> None:
    for i, v in enumerate(polygon):
        if len(v) != 2 or not (-90 <= v[0] <= 90 and -180 <= v[1] <= 180):
            raise HTTPException(422, f"polygon vertex {i} is not a valid [lat, lon]")


def register_field_routes(app: FastAPI, *, dash, kernel, backend, store: FieldStore,
                          plan_json) -> None:
    """Wire the field routes onto the app. ``plan_json`` is web.app._plan_json
    (passed in to keep this module free of a circular import)."""

    @app.get("/api/fields/lookup")
    async def field_lookup(lat: float, lon: float) -> dict:
        field = store.lookup(lat, lon)
        if field is None:
            detail = "no field found at this point"
            if store.public_data_error:
                detail += f" ({store.public_data_error})"
            raise HTTPException(404, detail)
        return field.to_json()

    @app.get("/api/fields")
    async def field_list() -> list[dict]:
        return [f.to_json() for f in store.list()]

    @app.post("/api/fields")
    async def field_save(body: FieldIn) -> dict:
        _validate_polygon(body.polygon)
        return store.save(body.name, body.polygon).to_json()

    @app.put("/api/fields/{field_id}")
    async def field_update(field_id: str, body: FieldPatch) -> dict:
        if body.polygon is not None:
            _validate_polygon(body.polygon)
        try:
            return store.update(field_id, name=body.name, polygon=body.polygon).to_json()
        except KeyError:
            raise HTTPException(404, f"unknown field {field_id!r}") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None

    @app.post("/api/fields/{field_id}/plan")
    async def field_plan(field_id: str, params: CoverageParams) -> dict:
        field = store.get(field_id)
        if field is None:
            raise HTTPException(404, f"unknown field {field_id!r} -- save it first")

        # No trailing rtl/land: the drone holds at the finishing point and the
        # operator decides what happens next (RTH / LAND buttons, or chat).
        plan = MissionPlan(original_prompt=f"{FIELD_PROMPT_PREFIX}{field.name}")
        plan.steps = [
            MissionStep("takeoff", {"alt_m": params.alt_m},
                        description=f"climb to {params.alt_m:.0f} m"),
            MissionStep("pattern", {
                "shape": "field_coverage", "polygon": field.polygon,
                "swath_width_m": params.swath_width_m, "overlap": params.overlap,
                "angle_deg": params.angle_deg, "headland_m": params.headland_m,
                "speed_m_s": params.speed_m_s, "alt_m": params.alt_m,
            }, description=f"cover '{field.name}' ({field.area_ha:.1f} ha)"),
        ]

        state = await backend.get_state()
        errors = validate_plan(plan, state, kernel)
        if errors:
            return {"ok": False, "errors": errors}

        # Param tweaks re-plan repeatedly: drop superseded drafts for the same
        # field so dash.pending doesn't accumulate garbage.
        stale = [pid for pid, p in dash.pending.items()
                 if p.original_prompt == plan.original_prompt]
        for pid in stale:
            dash.pending.pop(pid, None)
        dash.pending[plan.id] = plan

        wps = plan.expanded_waypoints
        dist = sum(haversine_distance(a.lat, a.lon, b.lat, b.lon)
                   for a, b in zip(wps, wps[1:]))
        lanes = sum(1 for w in wps if w.tag == "coverage")
        return {
            "ok": True,
            "plan": plan_json(plan, state),
            "can_execute": not dash.mission_running,
            "field": field.to_json(),
            "stats": {
                "lanes": lanes,
                "distance_m": round(dist, 1),
                "duration_min": round(dist / params.speed_m_s / 60.0, 1),
                "area_ha": round(ring_area_ha(field.polygon), 3),
            },
        }
