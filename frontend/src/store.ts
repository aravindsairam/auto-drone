import { create } from "zustand";
import type {
  ChatMessage, Config, CoverageParams, DroneState, Field, FieldMode,
  FieldPlanStats, MissionEvent, MissionState, Plan, StepStatus, WSMessage,
} from "./types";

// Ag-honest defaults: 7 m swath, 10% overlap, typical spraying speed.
const DEFAULT_COVERAGE: CoverageParams = {
  swath_width_m: 7, overlap: 0.1, angle_deg: null,
  speed_m_s: 5, alt_m: 10, headland_m: null,
};

const FLOWN_PATH_MAX = 5000;
const FLOWN_MIN_STEP_M = 0.3;
const EVENTS_MAX = 200;

function approxDistanceM(a: [number, number], b: [number, number]): number {
  const dLat = (b[0] - a[0]) * 111_320;
  const dLon = (b[1] - a[1]) * 111_320 * Math.cos((a[0] * Math.PI) / 180);
  return Math.hypot(dLat, dLon);
}

interface Store {
  connected: boolean;
  config: Config | null;
  telemetry: DroneState | null;
  flownPath: [number, number][];
  events: MissionEvent[];
  messages: ChatMessage[];
  plan: Plan | null;
  missionState: MissionState;
  stepStatus: Record<number, StepStatus>; // by step index, derived from events
  showPlanned: boolean;
  killTripped: boolean;

  // field coverage (agriculture module)
  fieldMode: FieldMode;
  activeField: Field | null;
  draftPolygon: [number, number][]; // vertices while drawing/editing
  fieldNotice: string | null;       // lookup misses / plan errors
  fieldStats: FieldPlanStats | null;
  coverage: CoverageParams;

  setConnected: (connected: boolean) => void;
  setConfig: (config: Config) => void;
  setShowPlanned: (show: boolean) => void;
  setMissionState: (s: MissionState) => void;
  setPlan: (plan: Plan | null) => void;
  addMessage: (m: ChatMessage) => void;
  setKillTripped: (tripped: boolean) => void;
  resetMission: () => void;
  handleWs: (msg: WSMessage) => void;

  setFieldMode: (m: FieldMode) => void;
  setActiveField: (f: Field | null) => void;
  setDraftPolygon: (p: [number, number][]) => void;
  setFieldNotice: (n: string | null) => void;
  setFieldStats: (s: FieldPlanStats | null) => void;
  setCoverage: (patch: Partial<CoverageParams>) => void;
  clearField: () => void;
}

export const useStore = create<Store>()((set) => ({
  connected: false,
  config: null,
  telemetry: null,
  flownPath: [],
  events: [],
  messages: [{ role: "assistant", text: "Ready. Describe a mission." }],
  plan: null,
  missionState: "idle",
  stepStatus: {},
  showPlanned: false,
  killTripped: false,

  fieldMode: "idle",
  activeField: null,
  draftPolygon: [],
  fieldNotice: null,
  fieldStats: null,
  coverage: DEFAULT_COVERAGE,

  setConnected: (connected) => set({ connected }),
  setConfig: (config) => set({ config }),
  setShowPlanned: (showPlanned) => set({ showPlanned }),
  setMissionState: (missionState) => set({ missionState }),
  setPlan: (plan) => set({ plan, stepStatus: {} }),
  addMessage: (m) => set((s) => ({ messages: [...s.messages, m] })),
  setKillTripped: (killTripped) => set({ killTripped }),
  resetMission: () =>
    set({ plan: null, stepStatus: {}, showPlanned: false, missionState: "idle" }),

  setFieldMode: (fieldMode) => set({ fieldMode }),
  setActiveField: (activeField) => set({ activeField }),
  setDraftPolygon: (draftPolygon) => set({ draftPolygon }),
  setFieldNotice: (fieldNotice) => set({ fieldNotice }),
  setFieldStats: (fieldStats) => set({ fieldStats }),
  setCoverage: (patch) => set((s) => ({ coverage: { ...s.coverage, ...patch } })),
  clearField: () =>
    set({ activeField: null, fieldMode: "idle", draftPolygon: [],
          fieldNotice: null, fieldStats: null }),

  handleWs: (msg) =>
    set((s) => {
      switch (msg.type) {
        case "hello": {
          // Reconnect mid-mission: adopt the server's live picture.
          const patch: Partial<Store> = { telemetry: msg.state, events: msg.events };
          if (msg.mission.running && msg.mission.plan) {
            const stepStatus: Record<number, StepStatus> = {};
            msg.mission.plan.steps.forEach((st, i) => (stepStatus[i] = st.status));
            Object.assign(patch, {
              plan: msg.mission.plan,
              missionState: "executing" as MissionState,
              showPlanned: true,
              stepStatus,
            });
          }
          return patch;
        }

        case "telemetry": {
          const t = msg.state;
          let flownPath = s.flownPath;
          if (t.armed) {
            const point: [number, number] = [t.lat, t.lon];
            const last = flownPath[flownPath.length - 1];
            if (!last || approxDistanceM(last, point) >= FLOWN_MIN_STEP_M) {
              flownPath = [...flownPath.slice(-(FLOWN_PATH_MAX - 1)), point];
            }
          }
          return { telemetry: t, flownPath };
        }

        case "mission": {
          const e = msg.event;
          const events = [...s.events.slice(-(EVENTS_MAX - 1)), e];
          const patch: Partial<Store> = { events };
          const stepStatus = { ...s.stepStatus };
          switch (e.event) {
            case "plan_start":
              patch.missionState = "executing";
              break;
            case "step_start":
              if (e.index !== undefined) stepStatus[e.index] = "executing";
              break;
            case "step_done":
              if (e.index !== undefined) stepStatus[e.index] = "completed";
              break;
            case "plan_done":
              patch.missionState = "completed";
              patch.messages = [...s.messages, { role: "system", text: "Mission completed." }];
              break;
            case "abort":
              patch.missionState = "aborted";
              patch.messages = [...s.messages, {
                role: "system",
                text: `ABORTED: ${e.reason ?? "unknown"} — failsafe: ${e.failsafe ?? "?"}`,
              }];
              break;
            case "preflight_failed":
              patch.missionState = "aborted";
              patch.messages = [...s.messages, {
                role: "system",
                text: `Preflight failed: ${(e.reasons ?? []).join(", ")}`,
              }];
              break;
          }
          patch.stepStatus = stepStatus;
          return patch;
        }
      }
    }),
}));
