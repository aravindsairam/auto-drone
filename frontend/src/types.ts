// Wire types — mirror the JSON emitted by src/autodrone/web/app.py.

export interface DroneState {
  lat: number;
  lon: number;
  alt_m: number;
  heading_deg: number;
  speed_m_s: number;
  armed: boolean;
  mode: string;
  battery_pct: number;
  gps_ok: boolean;
  ekf_ok: boolean;
  home_lat: number | null;
  home_lon: number | null;
  home_set: boolean;
  timestamp: number;
}

export interface Config {
  tile_url: string;
  geofence: {
    max_radius_from_home_m: number;
    min_altitude_m: number;
    max_altitude_m: number;
  };
  deadman_s: number;
  on_client_loss: string;
  killswitch_action: string;
  approval_required: boolean;
}

export type StepStatus = "pending" | "executing" | "completed" | "failed" | "aborted";

export interface PlanStep {
  id: string;
  action: string;
  params: Record<string, unknown>;
  description: string;
  status: StepStatus;
  wp_count: number;
}

export interface PlanWaypoint {
  lat: number;
  lon: number;
  alt_m: number;
  heading_deg: number | null;
  // Coverage semantics of the leg arriving here ("coverage" | "turn"), set by
  // field plans; null for ordinary maneuvers.
  tag: string | null;
}

export interface Plan {
  plan_id: string;
  prompt: string;
  status: string;
  steps: PlanStep[];
  waypoints: PlanWaypoint[];
  summary: {
    waypoints: number;
    alt_min_m?: number;
    alt_max_m?: number;
    max_dist_m?: number;
  };
}

// Executor progress events, verbatim from MissionExecutor._emit (+ ts).
export interface MissionEvent {
  ts: number;
  event: "plan_start" | "step_start" | "step_done" | "plan_done" | "abort" | "preflight_failed";
  plan_id?: string;
  index?: number;
  action?: string;
  reason?: string;
  failsafe?: string;
  reasons?: string[];
  lat?: number;
  lon?: number;
  alt_m?: number;
  heading_deg?: number;
}

export type MissionState =
  | "idle"
  | "planning"
  | "planned"
  | "confirming"
  | "executing"
  | "completed"
  | "aborted";

export interface ChatMessage {
  role: "user" | "assistant" | "system";
  text: string;
  plan?: Plan;
}

export type WSMessage =
  | { type: "hello"; state: DroneState; mission: { running: boolean; plan: Plan | null }; events: MissionEvent[] }
  | { type: "telemetry"; state: DroneState }
  | { type: "mission"; event: MissionEvent };

// ---------- field coverage (agriculture module) ----------

export interface Field {
  id: string;
  name: string;
  polygon: [number, number][]; // [[lat, lon], ...] open ring
  source: string;              // "user" | "ftw" | "ftw-edited"
  area_ha: number;
}

export interface CoverageParams {
  swath_width_m: number;
  overlap: number;             // fraction [0, 0.9)
  angle_deg: number | null;    // null = auto (longest edge)
  speed_m_s: number;
  alt_m: number;
  headland_m: number | null;   // null = one swath width
}

export interface FieldPlanStats {
  lanes: number;
  distance_m: number;
  duration_min: number;
  area_ha: number;
}

export type FieldPlanResponse =
  | { ok: true; plan: Plan; can_execute: boolean; field: Field; stats: FieldPlanStats }
  | { ok: false; errors?: string[] };

export type FieldMode = "idle" | "draw" | "edit";
