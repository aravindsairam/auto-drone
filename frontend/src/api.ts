import type { Config, CoverageParams, Field, FieldPlanResponse, Plan } from "./types";

// Thin fetch helpers. Non-2xx responses resolve to { ok: false, error } so
// callers render the failure in the chat instead of throwing.

export interface ApiError {
  ok: false;
  error: string;
}

async function request<T>(path: string, method: string, body?: unknown): Promise<T | ApiError> {
  try {
    const res = await fetch(path, {
      method,
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      return { ok: false, error: data.detail ?? `${res.status} ${res.statusText}` };
    }
    return data as T;
  } catch {
    return { ok: false, error: "connection error — is the backend running?" };
  }
}

const post = <T,>(path: string, body?: unknown) => request<T>(path, "POST", body);
const put = <T,>(path: string, body?: unknown) => request<T>(path, "PUT", body);
const get = <T,>(path: string) => request<T>(path, "GET");

export type PlanResponse =
  | { ok: true; plan: Plan; can_execute: boolean }
  | { ok: false; errors?: string[]; error?: string };

export const api = {
  config: async (): Promise<Config> => (await fetch("/api/config")).json(),
  plan: (prompt: string) => post<PlanResponse>("/api/plan", { prompt }),
  execute: (planId: string) => post<{ ok: true }>(`/api/execute/${planId}`),
  reject: (planId: string) => post<{ ok: true }>(`/api/reject/${planId}`),
  abort: () => post<{ ok: true }>("/api/abort"),
  takeoff: (altM: number) => post<{ ok: true }>("/api/takeoff", { alt_m: altM }),
  land: () => post<{ ok: true }>("/api/land"),
  rtl: () => post<{ ok: true }>("/api/rtl"),
  kill: () => post<{ ok: true; action: string }>("/api/kill"),
  killReset: () => post<{ ok: true }>("/api/kill/reset"),

  fieldLookup: (lat: number, lon: number) =>
    get<Field>(`/api/fields/lookup?lat=${lat}&lon=${lon}`),
  fields: () => get<Field[]>("/api/fields"),
  fieldSave: (name: string, polygon: [number, number][]) =>
    post<Field>("/api/fields", { name, polygon }),
  fieldUpdate: (id: string, patch: { name?: string; polygon?: [number, number][] }) =>
    put<Field>(`/api/fields/${id}`, patch),
  fieldPlan: (id: string, params: CoverageParams) =>
    post<FieldPlanResponse>(`/api/fields/${id}/plan`, params),
};

export function isApiError(r: unknown): r is ApiError {
  return typeof r === "object" && r !== null && (r as ApiError).ok === false;
}
