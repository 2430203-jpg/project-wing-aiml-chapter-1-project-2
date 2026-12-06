import { useEffect, useState } from "react";
import { withApiKeyHeaders } from "../apiAuth";

export const API = "/api/experiments";
export type Point = { lat: number; lon: number; alt_m: number };
export type Simulator = "python" | "unreal";
export type Capabilities = {
  python: { available: boolean };
  unreal: {
    available: boolean; state: "ready" | "busy" | "disconnected"; reason: string;
    home: Point | null; level?: string; max_speed_mps?: number;
  };
};
export type Bounds = { south: number; west: number; north: number; east: number };
export type Hazard = {
  kind: "flood" | "fire"; location: Point; trigger_s: number; development_s: number;
  peak_s: number; recession_s: number; radius_m: number; peak_depth_m: number | null; peak_intensity: number | null;
};
export type Sensor = {
  interval_s: number; noise_sd: number; bias: number; dropout: number; outage_start_s: number | null;
  outage_end_s: number | null; stale_intervals: number; jump_limit: number | null; stuck_samples: number;
};
export type Weather = {
  preset: "clear" | "storm" | "dry_wind"; rainfall_mm_h: number | null; wind_speed_mps: number | null;
  air_temperature_c: number | null; end_wind_speed_mps: number | null;
};
export type Scenario = {
  schema_version: string; id: string; revision: number; name: string; description: string; seed: number;
  region_id: string; bounds: Bounds; zone_rows: number; zone_cols: number; hazard_zones: string[];
  hazards: Hazard[]; weather: Weather; sensors: Record<string, Sensor>;
  duration_s: number; speed_multiplier: number; evaluation_only: boolean;
};
export type Plan = {
  strategy: "fixed" | "adaptive"; objective: string; waypoints: Point[]; speed_mps: number; altitude_agl_m: number;
  reserve_pct: number; investigation_dwell_s: number; automatic_investigation: boolean; initial_battery_pct: number;
  detector: "threshold" | "yolo"; risk_model: "baseline" | "lstm"; drone_id: string;
  adaptive?: Record<string, number>;
};
export type Run = {
  id: string; scenario: Scenario; plan: Plan; status: string; sim_s: number; failure: string | null;
  detector: { version: string }; risk_model: { version: string }; simulator: Simulator;
};
export type Route = { home: Point; waypoints: Point[]; distance_m: number; duration_s: number; battery_pct: number };
export type Health = {
  sensor: string; status: string; reason: string; expected_interval_s: number; last_capture_at: string | null;
  expected: number; received: number; missing: number; dropout: number; invalid: number;
};
export type Command = {
  command: { id: string; run_id: string; action: string; incident_id: string | null }; state: string; reason: string;
  updated_at: string; issued_at: string; expires_at: string;
};
export type Telemetry = {
  position: Point; battery_pct: number; distance_m: number; health: Health[]; zone: string; capture_at: string;
  risk_status: string; forecast: Record<string, number>;
  altitude_above_home_m?: number;
};
export type TimelineEvent = {
  id: string; sim_s: number; recorded_at: string; kind: string; data: unknown;
};
export type Incident = {
  alert: { id: string; hazard: string; zone_id: string; status: string; verified: boolean };
  first_observed_at: string; last_observed_at: string; location: Point; explanation: string; observation_id: string;
  measurement: { metric: string; value: number; unit: string } | null; image_uri: string | null;
  detection: { model_version: string }; risk_model_version: string; health: Health[];
};
export type Reading = {
  arrived_at: string; capture_sim_s: number; available_sim_s: number;
  observation: { id: string; timestamp: string; sensor: string; readings: Record<string, number>; image_uri: string | null };
};
export type ReplayData = { duration_s: number; through_s: number; events: TimelineEvent[]; observations: Reading[] };
export type LiveData = {
  run: Run; source: string; connected: boolean; stale: boolean; commands: Command[]; recent_events: TimelineEvent[];
  limitations?: string[];
  telemetry: (TimelineEvent & { data: Telemetry }) | null;
};
export type Benchmark = {
  id: string; scenario: Scenario; additional_scenarios: Scenario[]; seeds: number[]; status: string; failure: string | null;
  results: Record<string, number | string | null>[]; run_ids: string[];
};
export type BenchmarkDetail = {
  benchmark: Benchmark; matching: string;
  variation: { plan_index: number; strategy: string; detector: string; risk_model: string; runs: number; failed_runs: number;
    totals?: { matched_events: number; missed_events: number; truth_events: number; alerts: number; false_alerts: number };
    metrics: Record<string, { n: number; mean: number | null; sd: number | null }> }[];
};

export const id = (prefix: string) => `${prefix}-${crypto.randomUUID()}`;
export const label = (value: string) => value.replaceAll("_", " ");
export const utc = (value: string) => new Date(value).toISOString().replace("T", " ").replace(/\.\d+Z$/, " UTC");
export const terminal = (status: string) => ["cancelled", "completed", "failed"].includes(status);
export const simulatorName = (simulator: Simulator) => simulator === "unreal" ? "Unreal Engine" : "Python numerical simulator";

export function flightAltitude(telemetry: Telemetry, simulator: Simulator) {
  if (simulator === "python") return `${telemetry.position.alt_m.toFixed(1)} m AGL`;
  const geographic = `${telemetry.position.alt_m.toFixed(1)} m geographic altitude`;
  return telemetry.altitude_above_home_m == null
    ? geographic : `${telemetry.altitude_above_home_m.toFixed(1)} m above home · ${geographic}`;
}

export const defaultPlan: Plan = {
  objective: "Monitor the scenario area", strategy: "fixed", waypoints: [], speed_mps: 10, altitude_agl_m: 30,
  reserve_pct: 20, initial_battery_pct: 100, investigation_dwell_s: 15, automatic_investigation: false,
  detector: "threshold", risk_model: "baseline", drone_id: "DRN-001",
};

export class ApiError extends Error {
  fields: Record<string, string>;
  constructor(message: string, fields: Record<string, string> = {}) {
    super(message);
    this.fields = fields;
  }
}

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const headers = withApiKeyHeaders(options?.headers);
  const response = await fetch(`${API}${path}`, headers ? { ...options, headers } : options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (Array.isArray(body.detail)) {
      const fields = Object.fromEntries(body.detail.map((item: { loc: string[]; msg: string }) =>
        [item.loc.slice(1).join("."), item.msg]));
      throw new ApiError(Object.values<string>(fields).join(" · "), fields);
    }
    throw new ApiError(body.detail || `API returned ${response.status}`);
  }
  return body as T;
}

export function write<T>(path: string, body: unknown, method = "POST", signal?: AbortSignal): Promise<T> {
  return request<T>(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
}

export function issue(run: Run, action: string, target?: Point, incidentId?: string, commandId = id("cmd")) {
  return write<Command>(`/runs/${run.id}/commands`, {
    id: commandId, run_id: run.id, drone_id: run.plan.drone_id, action, target, incident_id: incidentId,
  });
}

export function useResource<T>(path: string | null, interval = 0) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path: null });
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!path) return;
    let active = true;
    let timer: number | undefined;
    const controller = new AbortController();
    const fetchNext = async () => {
      try {
        const data = await request<T>(path, { signal: controller.signal });
        if (active) setState({ path, data });
      } catch (error) {
        if (active) setState((current) => ({
          path, error: String(error), data: current.path === path ? current.data : undefined,
        }));
      } finally {
        if (active && interval) timer = window.setTimeout(fetchNext, interval);
      }
    };
    void fetchNext();
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [path, interval, revision]);
  return { ...(state.path === path ? state : {}), loading: Boolean(path && state.path !== path),
    reload: () => setRevision((current) => current + 1) };
}

export function downloadJson(name: string, value: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
