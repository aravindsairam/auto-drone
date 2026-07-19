import { useCallback, useEffect, useRef, useState } from "react";
import { api, isApiError } from "../api";
import { useStore } from "../store";

// Overlay card on the map: shows the selected field, coverage parameters, and
// the plan/save/edit actions. Field plans reuse the chat plan-card + approval
// flow — this panel only *creates* plans; execution goes through ChatPanel.

const SPRAY_SPEED_WARN = 7; // m/s — faster than typical spraying

export function FieldPanel() {
  const fieldMode = useStore((s) => s.fieldMode);
  const activeField = useStore((s) => s.activeField);
  const draftPolygon = useStore((s) => s.draftPolygon);
  const fieldNotice = useStore((s) => s.fieldNotice);
  const fieldStats = useStore((s) => s.fieldStats);
  const coverage = useStore((s) => s.coverage);
  const missionState = useStore((s) => s.missionState);
  const setFieldMode = useStore((s) => s.setFieldMode);
  const setActiveField = useStore((s) => s.setActiveField);
  const setDraftPolygon = useStore((s) => s.setDraftPolygon);
  const setFieldNotice = useStore((s) => s.setFieldNotice);
  const setFieldStats = useStore((s) => s.setFieldStats);
  const setCoverage = useStore((s) => s.setCoverage);
  const clearField = useStore((s) => s.clearField);
  const setPlan = useStore((s) => s.setPlan);
  const setShowPlanned = useStore((s) => s.setShowPlanned);
  const setMissionState = useStore((s) => s.setMissionState);
  const addMessage = useStore((s) => s.addMessage);

  const [name, setName] = useState("");
  const [planning, setPlanning] = useState(false);
  // id of the field the current pending plan belongs to → param tweaks re-plan
  const plannedFieldId = useRef<string | null>(null);
  const debounce = useRef<number | undefined>(undefined);

  const busy = missionState === "executing" || missionState === "confirming";

  const planField = useCallback(async (silent: boolean) => {
    let field = useStore.getState().activeField;
    if (!field) return;
    setPlanning(true);
    // Public (FTW/OSM) fields aren't persisted, and /plan requires a saved
    // field — materialize a user copy first, then plan against its real id.
    if (field.source === "ftw") {
      const saved = await api.fieldSave(field.name || "field", field.polygon);
      if (isApiError(saved)) {
        setPlanning(false);
        setFieldNotice(`Save failed: ${saved.error}`);
        return;
      }
      setActiveField(saved);
      field = saved;
    }
    const res = await api.fieldPlan(field.id, useStore.getState().coverage);
    setPlanning(false);
    if (isApiError(res) || !res.ok) {
      // failure bodies carry either `error` (transport/HTTP) or `errors` (validation)
      const r = res as { error?: string; errors?: string[] };
      const detail = r.errors?.join("; ") ?? r.error ?? "planning failed";
      setFieldNotice(`Route planning failed: ${detail}`);
      return;
    }
    setFieldNotice(null);
    setFieldStats(res.stats);
    setPlan(res.plan);
    setShowPlanned(true);
    setMissionState("planned");
    plannedFieldId.current = field.id;
    if (!silent) {
      const st = res.stats;
      addMessage({
        role: "assistant",
        text: `Coverage route for "${field.name}" — ${st.lanes} lanes · `
          + `${(st.distance_m / 1000).toFixed(1)} km · ~${st.duration_min} min (dry run).`,
        plan: res.plan,
      });
    }
  }, [addMessage, setActiveField, setFieldNotice, setFieldStats, setMissionState, setPlan, setShowPlanned]);

  // Param tweaks silently re-plan the already-planned field (debounced).
  useEffect(() => {
    if (!activeField || plannedFieldId.current !== activeField.id) return;
    if (useStore.getState().missionState !== "planned") return;
    window.clearTimeout(debounce.current);
    debounce.current = window.setTimeout(() => planField(true), 450);
    return () => window.clearTimeout(debounce.current);
  }, [coverage, activeField, planField]);

  const startDraw = () => {
    setFieldNotice(null);
    setActiveField(null);
    setDraftPolygon([]);
    setName("");
    setFieldMode("draw");
  };

  const saveDrawn = async () => {
    const res = await api.fieldSave(name.trim() || "unnamed field", draftPolygon);
    if (isApiError(res)) { setFieldNotice(`Save failed: ${res.error}`); return; }
    setActiveField(res);
    setDraftPolygon([]);
    setFieldMode("idle");
    setFieldNotice(null);
  };

  const startEdit = () => {
    if (!activeField) return;
    setDraftPolygon([...activeField.polygon]);
    setFieldMode("edit");
  };

  const saveEdit = async () => {
    if (!activeField) return;
    const res = await api.fieldUpdate(activeField.id, { polygon: draftPolygon });
    if (isApiError(res)) { setFieldNotice(`Save failed: ${res.error}`); return; }
    setActiveField(res); // public fields come back as a new shadowing copy
    setDraftPolygon([]);
    setFieldMode("idle");
    plannedFieldId.current = null; // shape changed → route must be re-planned
    setFieldStats(null);
  };

  const dismiss = () => {
    plannedFieldId.current = null;
    clearField();
  };

  // -- render --------------------------------------------------------------

  if (fieldMode === "draw") {
    return (
      <div className="field-panel">
        <div className="field-panel__title">DRAW FIELD</div>
        <div className="field-panel__hint">
          Click the map to add corners ({draftPolygon.length} placed, need ≥ 3).
        </div>
        <input
          className="field-panel__name"
          placeholder="field name"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <div className="field-panel__actions">
          <button className="btn btn--ghost btn--sm" onClick={dismiss}>Cancel</button>
          <button className="btn btn--ghost btn--sm"
                  disabled={draftPolygon.length === 0}
                  onClick={() => setDraftPolygon(draftPolygon.slice(0, -1))}>
            Undo
          </button>
          <button className="btn btn--blue btn--sm"
                  disabled={draftPolygon.length < 3}
                  onClick={saveDrawn}>
            Save field
          </button>
        </div>
        {fieldNotice && <div className="field-panel__notice">{fieldNotice}</div>}
      </div>
    );
  }

  if (fieldMode === "edit" && activeField) {
    return (
      <div className="field-panel">
        <div className="field-panel__title">EDIT — {activeField.name}</div>
        <div className="field-panel__hint">
          Drag corners to move · click a midpoint to add · right-click a corner
          to remove.
        </div>
        <div className="field-panel__actions">
          <button className="btn btn--ghost btn--sm"
                  onClick={() => { setDraftPolygon([]); setFieldMode("idle"); }}>
            Cancel
          </button>
          <button className="btn btn--blue btn--sm" onClick={saveEdit}>
            Save changes
          </button>
        </div>
        {fieldNotice && <div className="field-panel__notice">{fieldNotice}</div>}
      </div>
    );
  }

  if (!activeField) {
    // Idle: either a lookup miss notice, or a quiet hint.
    return (
      <div className="field-panel field-panel--min">
        {fieldNotice
          ? <div className="field-panel__notice">{fieldNotice}</div>
          : <div className="field-panel__hint">Click a field on the map to plan coverage.</div>}
        <div className="field-panel__actions">
          <button className="btn btn--ghost btn--sm" onClick={startDraw}>Draw field</button>
          {fieldNotice && (
            <button className="btn btn--ghost btn--sm" onClick={() => setFieldNotice(null)}>
              Dismiss
            </button>
          )}
        </div>
      </div>
    );
  }

  const num = (v: string) => (v === "" ? null : Number(v));

  return (
    <div className="field-panel">
      <div className="field-panel__title">
        {activeField.name.toUpperCase()}
        <span className={`field-badge field-badge--${activeField.source}`}>
          {activeField.source === "user" ? "yours"
            : activeField.source === "ftw-edited" ? "edited" : "public"}
        </span>
      </div>
      <div className="field-panel__hint">{activeField.area_ha.toFixed(2)} ha</div>

      <div className="field-form">
        <label>Swath (m)
          <input type="number" min={0.5} max={50} step={0.5} value={coverage.swath_width_m}
                 onChange={(e) => setCoverage({ swath_width_m: Number(e.target.value) })} />
        </label>
        <label>Overlap (%)
          <input type="number" min={0} max={80} step={5} value={Math.round(coverage.overlap * 100)}
                 onChange={(e) => setCoverage({ overlap: Number(e.target.value) / 100 })} />
        </label>
        <label>Angle (°)
          <input type="number" min={-360} max={360} step={5}
                 placeholder="auto" value={coverage.angle_deg ?? ""}
                 onChange={(e) => setCoverage({ angle_deg: num(e.target.value) })} />
        </label>
        <label className={coverage.speed_m_s > SPRAY_SPEED_WARN ? "field-form--warn" : ""}>
          Speed (m/s)
          <input type="number" min={0.5} max={20} step={0.5} value={coverage.speed_m_s}
                 onChange={(e) => setCoverage({ speed_m_s: Number(e.target.value) })} />
        </label>
        <label>Altitude (m)
          <input type="number" min={1} max={120} step={1} value={coverage.alt_m}
                 onChange={(e) => setCoverage({ alt_m: Number(e.target.value) })} />
        </label>
        <label>Headland (m)
          <input type="number" min={0} max={100} step={1}
                 placeholder="= swath" value={coverage.headland_m ?? ""}
                 onChange={(e) => setCoverage({ headland_m: num(e.target.value) })} />
        </label>
      </div>
      {coverage.speed_m_s > SPRAY_SPEED_WARN && (
        <div className="field-panel__warn">faster than typical spraying (≤ 7 m/s)</div>
      )}

      {fieldStats && (
        <div className="field-panel__stats">
          {fieldStats.lanes} lanes · {(fieldStats.distance_m / 1000).toFixed(1)} km
          · ~{fieldStats.duration_min} min
        </div>
      )}

      <div className="field-panel__actions">
        <button className="btn btn--ghost btn--sm" onClick={dismiss}>Clear</button>
        <button className="btn btn--ghost btn--sm" disabled={busy} onClick={startEdit}>
          Edit shape
        </button>
        <button className="btn btn--blue btn--sm" disabled={busy || planning}
                onClick={() => planField(false)}>
          {planning ? "Planning…" : "Plan route"}
        </button>
      </div>
      {fieldNotice && <div className="field-panel__notice">{fieldNotice}</div>}
    </div>
  );
}
