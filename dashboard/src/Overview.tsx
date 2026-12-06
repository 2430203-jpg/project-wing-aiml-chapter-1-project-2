import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  TileLayer,
  Tooltip,
} from "react-leaflet";
import { alertsWebSocketUrl, withApiKeyHeaders } from "./apiAuth";

type Alert = {
  id: string;
  region_id: string;
  zone_id: string;
  hazard: string;
  severity: string;
  verified: boolean;
  risk_score: number | null;
  message: string;
  status: string;
  created_at: string;
  updated_at: string;
};

type Risk = {
  region_id: string;
  zone_id: string;
  hazard: string;
  score: number;
  horizon_hours: number;
  model_version: string;
  timestamp: string;
  drivers: Record<string, number>;
};

type MonitoringArea = { zone_id: string; label: string };
type MonitoringRegion = { region_id: string; label: string; areas: MonitoringArea[] };
type AreaForecast = MonitoringArea & {
  source: "area_readings" | "shared_rainfall" | "awaiting_readings";
  forecasts: Risk[];
  landslide_evidence?: {
    rainfall_mm_h: number;
    rainfall_source: "area" | "valley";
    soil_moisture_fraction: number | null;
    terrain_susceptibility: number;
  } | null;
};

const hazardFilters = [
  { id: "all", label: "All risks" },
  { id: "flood", label: "Flood" },
  { id: "landslide", label: "Landslide" },
] as const;
type ForecastHazard = (typeof hazardFilters)[number]["id"];

const forecastSource: Record<AreaForecast["source"], string> = {
  area_readings: "Area sensor readings",
  shared_rainfall: "Shared rainfall estimate",
  awaiting_readings: "Awaiting sensor readings",
};

type Observation = {
  id: string;
  region_id: string;
  zone_id: string;
  patrol_id: string;
  sensor: string;
  timestamp: string;
  position: { lat: number; lon: number; alt_m: number };
  readings: Record<string, number>;
};

type Anomaly = {
  region_id: string;
  zone_id: string;
  metric: string;
  method: string;
  score: number;
  timestamp: string;
  note: string;
};

const API = "/api";
const REFRESH_INTERVAL_MS = 15_000;

async function getJson<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = withApiKeyHeaders(init?.headers);
  const response = await fetch(url, headers ? { ...init, headers } : init);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = (await response.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // The response may not contain JSON.
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

function formatTime(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Unknown time"
    : date.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}

function riskTone(score: number) {
  if (score >= 0.7) return "critical";
  if (score >= 0.4) return "elevated";
  return "steady";
}

function riskColor(score: number) {
  if (score >= 0.7) return "#fb7185";
  if (score >= 0.4) return "#fbbf24";
  return "#34d399";
}

function formatRiskScore(risk: Risk) {
  return `${Math.round(risk.score * 100)}${risk.hazard === "landslide" ? "/100" : "%"}`;
}

function LandslideInputs({ evidence }: { evidence: NonNullable<AreaForecast["landslide_evidence"]> }) {
  return (
    <dl className="landslide-inputs" aria-label="Landslide model inputs">
      <div>
        <dt>Rainfall</dt>
        <dd>{evidence.rainfall_mm_h.toFixed(1)} mm/h <small>{evidence.rainfall_source === "area" ? "Area reading" : "Valley reading"}</small></dd>
      </div>
      <div>
        <dt>Soil moisture</dt>
        <dd>{evidence.soil_moisture_fraction === null
          ? <>Training baseline <small>Awaiting area reading</small></>
          : <>{Math.round(evidence.soil_moisture_fraction * 100)}% <small>Area reading</small></>}</dd>
      </div>
      <div>
        <dt>Terrain susceptibility</dt>
        <dd>{Math.round(evidence.terrain_susceptibility * 100)}/100 <small>Training map setting</small></dd>
      </div>
    </dl>
  );
}

function readingSummary(readings: Record<string, number>) {
  const entries = Object.entries(readings).slice(0, 3);
  return entries
    .map(([key, value]) => `${key.replaceAll("_", " ")} ${value.toFixed(2)}`)
    .join(" · ");
}

function RegionPicker({
  regions, regionId, zoneId, onSelect,
}: {
  regions: MonitoringRegion[];
  regionId: string;
  zoneId: string;
  onSelect: (region: string, zone?: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState<string | null>(null);
  const [highlight, setHighlight] = useState(-1);
  const query = search?.trim().toLowerCase() ?? "";
  const options = regions.flatMap((region) => {
    const insideRegion = `${region.label} ${region.region_id}`.toLowerCase().includes(query);
    return [
      ...(insideRegion ? [{ regionId: region.region_id, zoneId: "", label: region.label, detail: "All areas" }] : []),
      ...region.areas
        .filter((area) => insideRegion || `${area.label} ${area.zone_id}`.toLowerCase().includes(query))
        .map((area) => ({ regionId: region.region_id, zoneId: area.zone_id, label: area.label, detail: region.label })),
    ];
  });
  const region = regions.find((entry) => entry.region_id === regionId);
  const label = region?.areas.find((area) => area.zone_id === zoneId)?.label ?? region?.label ?? regionId;
  const choose = (option: (typeof options)[number]) => {
    onSelect(option.regionId, option.zoneId);
    setSearch(null);
    setHighlight(-1);
    setOpen(false);
  };

  return (
    <form className="region-form"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={(event) => {
        if (!event.currentTarget.contains(document.activeElement)) setOpen(false);
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          setOpen(false);
          setHighlight(-1);
          setSearch(null);
        }
      }}
      onSubmit={(event) => {
        event.preventDefault();
        const option = options[highlight] ?? options.find((entry) => query ? entry.label.toLowerCase() === query
          : entry.regionId === regionId && entry.zoneId === zoneId) ?? options[0];
        if (option) choose(option);
      }}
    >
      <label htmlFor="region-input">Monitoring region</label>
      <div className="region-control">
        <input id="region-input" value={search ?? label} autoComplete="off" role="combobox"
          aria-autocomplete="list" aria-expanded={open} aria-controls="region-options"
          aria-activedescendant={open && options[highlight] ? `region-option-${highlight}` : undefined}
          onFocus={(event) => { event.target.select(); setOpen(true); }}
          onClick={() => setOpen(true)}
          onChange={(event) => { setSearch(event.target.value); setHighlight(-1); setOpen(true); }}
          onKeyDown={(event) => {
            if (event.key === "Escape") {
              setOpen(false);
              setHighlight(-1);
              setSearch(null);
              event.preventDefault();
            }
            if ((event.key === "ArrowDown" || event.key === "ArrowUp") && options.length) {
              event.preventDefault();
              setOpen(true);
              setHighlight((index) => index < 0 ? (event.key === "ArrowDown" ? 0 : options.length - 1)
                : (index + (event.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
            }
          }}
        />
        <button type="submit" className="region-button">Open area</button>
      </div>
      <ul id="region-options" className="region-options" role="listbox" aria-label="Monitoring areas" hidden={!open}>
        {options.map((option, index) => (
          <li key={option.zoneId || option.regionId} id={`region-option-${index}`} role="option"
            aria-selected={highlight < 0 ? option.regionId === regionId && option.zoneId === zoneId : highlight === index}
            onMouseDown={(event) => event.preventDefault()}
            onClick={() => choose(option)}>
            <strong>{option.label}</strong><small>{option.detail}</small>
          </li>
        ))}
        {!options.length && <li role="presentation" className="region-no-results">{query ? "No matching areas" : "Loading monitoring areas…"}</li>}
      </ul>
    </form>
  );
}

export default function Overview() {
  const [regionId, setRegionId] = useState("darjeeling-live");
  const [regions, setRegions] = useState<MonitoringRegion[]>([]);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [areaForecasts, setAreaForecasts] = useState<AreaForecast[]>([]);
  const [hazardFilter, setHazardFilter] = useState<ForecastHazard>("all");
  const [anomalies, setAnomalies] = useState<Anomaly[]>([]);
  const [alertsError, setAlertsError] = useState(false);
  const [riskError, setRiskError] = useState(false);
  const [anomaliesError, setAnomaliesError] = useState(false);
  const [observationsByZone, setObservationsByZone] = useState<
    Record<string, Observation[]>
  >({});
  const [selectedZone, setSelectedZone] = useState("");
  const [apiError, setApiError] = useState("");
  const [apiState, setApiState] = useState<"connecting" | "online" | "degraded" | "offline">("connecting");
  const [streamState, setStreamState] = useState<
    "connecting" | "live" | "offline"
  >("connecting");
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [acknowledging, setAcknowledging] = useState<string | null>(null);
  const refreshId = useRef(0);

  const areas = useMemo(() => areaForecasts.length ? areaForecasts
    : regions.find((region) => region.region_id === regionId)?.areas ?? [], [areaForecasts, regionId, regions]);
  const visibleForecasts = useMemo(() => areaForecasts.map((area) => ({
    ...area, forecasts: area.forecasts.filter((risk) => hazardFilter === "all" || risk.hazard === hazardFilter),
  })), [areaForecasts, hazardFilter]);
  const risks = useMemo(() => visibleForecasts.flatMap((area) => area.forecasts), [visibleForecasts]);
  const forecastsByZone = useMemo(
    () => new Map(visibleForecasts.map((area) => [area.zone_id, area])),
    [visibleForecasts],
  );
  const activeZone = areas.some((area) => area.zone_id === selectedZone)
    ? selectedZone
    : (areas[0]?.zone_id ?? "");
  const activeArea = forecastsByZone.get(activeZone);
  const activeLabel = areas.find((area) => area.zone_id === activeZone)?.label;
  const activeObservations = observationsByZone[activeZone] ?? [];
  const activeRisks = activeArea?.forecasts ?? [];
  const highestRisk = risks.reduce<Risk | undefined>(
    (highest, risk) => !highest || risk.score > highest.score ? risk : highest, undefined,
  );
  const openAlerts = alerts.filter((alert) => alert.status === "open");
  const allObservations = useMemo(
    () => Object.values(observationsByZone).flat(),
    [observationsByZone],
  );

  const refresh = useCallback(async () => {
    const request = ++refreshId.current;
    setRefreshing(true);
    const errors: string[] = [];

    const [healthResult, alertResult, riskResult, anomalyResult, directoryResult] = await Promise.allSettled([
      getJson<{ status: string }>(`${API}/health`),
      getJson<Alert[]>(`${API}/regions/${encodeURIComponent(regionId)}/alerts`),
      getJson<AreaForecast[]>(`${API}/regions/${encodeURIComponent(regionId)}/forecast-coverage`),
      getJson<Anomaly[]>(`${API}/regions/${encodeURIComponent(regionId)}/anomalies`),
      getJson<MonitoringRegion[]>(`${API}/monitoring-areas`),
    ]);
    if (request !== refreshId.current) return;
    if (directoryResult.status === "fulfilled") setRegions(directoryResult.value);
    else errors.push("The monitoring area directory could not be loaded.");

    if (healthResult.status === "rejected") {
      errors.push(
        `API health: ${healthResult.reason instanceof Error ? healthResult.reason.message : "request failed"}`,
      );
    }

    if (alertResult.status === "fulfilled") {
      setAlertsError(false);
      setAlerts(
        [...alertResult.value].sort(
          (a, b) =>
            new Date(b.updated_at).getTime() -
            new Date(a.updated_at).getTime(),
        ),
      );
    } else {
      setAlertsError(true);
      errors.push(
        `Alerts: ${alertResult.reason instanceof Error ? alertResult.reason.message : "request failed"}`,
      );
    }

    if (riskResult.status === "fulfilled") {
      setRiskError(false);
      const nextAreas = riskResult.value;
      setAreaForecasts(nextAreas);
      const observations = await Promise.all(
        nextAreas.map(async ({ zone_id: zoneId }) => {
          try {
            const params = new URLSearchParams({ zone_id: zoneId });
            const rows = await getJson<Observation[]>(
              `${API}/regions/${encodeURIComponent(regionId)}/observations?${params}`,
            );
            return [zoneId, rows] as const;
          } catch (error) {
            errors.push(
              `History for ${zoneId}: ${error instanceof Error ? error.message : "request failed"}`,
            );
            return [zoneId, []] as const;
          }
        }),
      );
      if (request !== refreshId.current) return;
      setObservationsByZone(Object.fromEntries(observations));
    } else {
      setRiskError(true);
      errors.push(
        `Risk: ${riskResult.reason instanceof Error ? riskResult.reason.message : "request failed"}`,
      );
      setAreaForecasts([]);
      setObservationsByZone({});
    }

    if (anomalyResult.status === "fulfilled") {
      setAnomaliesError(false);
      setAnomalies(anomalyResult.value);
    } else {
      setAnomaliesError(true);
      setAnomalies([]);
      errors.push(
        `Anomalies: ${anomalyResult.reason instanceof Error ? anomalyResult.reason.message : "request failed"}`,
      );
    }

    setApiError(errors.join(" · "));
    setApiState(
      healthResult.status === "rejected"
        ? "offline"
        : errors.length
          ? "degraded"
          : "online",
    );
    setLastRefresh(new Date());
    setRefreshing(false);
  }, [regionId]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), REFRESH_INTERVAL_MS);
    return () => {
      window.clearInterval(timer);
      ++refreshId.current;
    };
  }, [refresh]);

  useEffect(() => {
    setStreamState("connecting");
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(
      alertsWebSocketUrl(`${protocol}//${window.location.host}`, API, regionId),
    );
    socket.onopen = () => setStreamState("live");
    socket.onmessage = (event: MessageEvent<string>) => {
      try {
        const alert = JSON.parse(event.data) as Alert;
        if (alert.region_id !== regionId) return;
        setAlerts((current) => [
          alert,
          ...current.filter((row) => row.id !== alert.id),
        ]);
      } catch {
        // Ignore malformed stream messages; the next refresh reconciles state.
      }
    };
    socket.onerror = () => setStreamState("offline");
    socket.onclose = () => setStreamState("offline");
    return () => {
      socket.onopen = socket.onmessage = socket.onclose = socket.onerror = null;
      socket.close();
    };
  }, [regionId]);

  const acknowledge = async (alert: Alert) => {
    setAcknowledging(alert.id);
    try {
      const params = new URLSearchParams({ region_id: regionId });
      const updated = await getJson<Alert>(
        `${API}/alerts/${encodeURIComponent(alert.id)}/acknowledge?${params}`,
        { method: "POST" },
      );
      setAlerts((current) =>
        current.map((row) => (row.id === updated.id ? updated : row)),
      );
    } catch (error) {
      setApiError(
        `Could not acknowledge alert: ${error instanceof Error ? error.message : "request failed"}`,
      );
    } finally {
      setAcknowledging(null);
    }
  };

  const mapPoints = useMemo(() => {
    return visibleForecasts.flatMap(({ zone_id: zoneId, label, forecasts: zoneRisks }) => {
      const rows = observationsByZone[zoneId] ?? [];
      if (!rows.length || !zoneRisks.length) return [];
      const latestObservation = rows.reduce((latest, row) =>
        new Date(row.timestamp).getTime() > new Date(latest.timestamp).getTime()
          ? row
          : latest,
      );
      return [{
        zoneId, label,
        risks: zoneRisks,
        score: Math.max(...zoneRisks.map((risk) => risk.score)),
        position: latestObservation.position,
      }];
    });
  }, [observationsByZone, visibleForecasts]);
  const mapCenter = (mapPoints.find((point) => point.zoneId === activeZone) ?? mapPoints[0])?.position;
  const selectedTrack = [...activeObservations]
    .sort(
      (a, b) =>
        new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
    )
    .map((row) => [row.position.lat, row.position.lon] as [number, number]);

  const selectArea = (nextRegion: string, nextZone = "") => {
    setSelectedZone(nextZone);
    if (nextRegion !== regionId) {
      ++refreshId.current;
      setRegionId(nextRegion);
      setAlerts([]);
      setAreaForecasts([]);
      setAnomalies([]);
      setObservationsByZone({});
    }
  };

  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="AeroSentinel dashboard">
          <span className="brand-mark" aria-hidden="true">A</span>
          <span>
            <span className="brand-name">AeroSentinel</span>
            <span className="brand-subtitle">FIELD OPERATIONS</span>
          </span>
        </a>
        <RegionPicker regions={regions} regionId={regionId} zoneId={selectedZone} onSelect={selectArea} />
        <div className="header-status">
          <span className={`live-indicator ${streamState}`} />
          <span>{streamState === "live" ? "Alert stream live" : streamState === "connecting" ? "Connecting alert stream" : "Alert stream offline"}</span>
          <button
            type="button"
            className="icon-button"
            onClick={() => void refresh()}
            disabled={refreshing}
            aria-label="Refresh dashboard data"
            title="Refresh now"
          >
            <span className={refreshing ? "refresh-icon spinning" : "refresh-icon"}>↻</span>
          </button>
        </div>
      </header>

      <section className="page-intro">
        <div>
          <p className="eyebrow">OPERATIONS OVERVIEW <span>/</span> {regionId}</p>
          <h1>Situation room</h1>
          <p className="intro-copy">
            Regional observations and alerts from the existing ingestion feed.
          </p>
        </div>
        <div className="refresh-meta">
          <span className={`connection-dot ${apiState}`} />
          <span>{refreshing ? "Syncing…" : apiState === "online" ? "API connected" : apiState === "degraded" ? "API partially available" : apiState === "offline" ? "API unavailable" : "Waiting for API"}</span>
          <span className="refresh-rate">Auto refresh · 15 sec</span>
        </div>
      </section>

      {apiError && (
        <div className="api-error" role="status">
          <span className="error-symbol">!</span>
          <div>
            <strong>Some live data could not be loaded</strong>
            <span>{apiError}</span>
          </div>
          <button type="button" onClick={() => void refresh()}>Retry</button>
        </div>
      )}

      <section className="metrics-grid" aria-label="Region summary">
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon risk-icon">⌁</span><span>Peak forecast risk</span></div>
          <div className="metric-value">{highestRisk ? formatRiskScore(highestRisk) : "—"}</div>
          <div className="metric-foot">{highestRisk ? `Forecasts in ${visibleForecasts.filter((area) => area.forecasts.length).length} of ${areas.length} areas` : "Awaiting forecast readings"}</div>
          <div className="metric-accent" style={{ background: highestRisk ? riskColor(highestRisk.score) : undefined }} />
        </article>
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon alert-icon">!</span><span>Open incidents</span></div>
          <div className="metric-value">{alerts.length ? openAlerts.length.toString().padStart(2, "0") : "—"}</div>
          <div className="metric-foot">{alerts.length ? `${alerts.length - openAlerts.length} acknowledged or resolved` : "No alert records returned"}</div>
          <div className="metric-accent amber" />
        </article>
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon zone-icon">◎</span><span>Monitored zones</span></div>
          <div className="metric-value">{areas.length ? areas.length.toString().padStart(2, "0") : "—"}</div>
          <div className="metric-foot">{allObservations.length} recent observations</div>
          <div className="metric-accent green" />
        </article>
        <article className="metric-card drone-card">
          <div className="metric-heading"><span className="metric-icon drone-icon">✦</span><span>Drone fleet</span></div>
          <div className="metric-value unavailable">Unavailable</div>
          <div className="metric-foot">Open Missions for managed simulator telemetry</div>
          <div className="metric-accent muted" />
        </article>
      </section>

      <section className="workspace-grid">
        <article className="panel map-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">REGION INTELLIGENCE</p>
              <h2>Risk &amp; field activity</h2>
            </div>
            <div className="map-legend">
              <span><i className="legend-dot green" /> Low</span>
              <span><i className="legend-dot amber" /> Elevated</span>
              <span><i className="legend-dot red" /> High</span>
            </div>
          </div>
          {mapCenter ? (
            <MapContainer
              key={`${regionId}/${activeZone}`}
              center={[mapCenter.lat, mapCenter.lon]}
              zoom={13}
              scrollWheelZoom
              className="operations-map"
            >
              <TileLayer
                attribution="&copy; OpenStreetMap contributors"
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
              />
              {selectedTrack.length > 1 && (
                <Polyline
                  positions={selectedTrack}
                  pathOptions={{ color: "#53a8f5", weight: 2, opacity: 0.75, dashArray: "5 7" }}
                />
              )}
              {mapPoints.map(({ zoneId, label, risks: zoneRisks, score, position }) => (
                <CircleMarker
                  key={zoneId}
                  center={[position.lat, position.lon]}
                  radius={7 + score * 11}
                  pathOptions={{
                    color: riskColor(score),
                    fillColor: riskColor(score),
                    fillOpacity: 0.24,
                    weight: activeZone === zoneId ? 3 : 2,
                  }}
                  eventHandlers={{ click: () => setSelectedZone(zoneId) }}
                >
                  <Tooltip>
                    <strong>{label}</strong><br />
                    {zoneRisks.map((risk) => `${risk.hazard} ${formatRiskScore(risk)}`).join(" · ")}<br />
                    Last reported position
                  </Tooltip>
                </CircleMarker>
              ))}
            </MapContainer>
          ) : (
            <div className="map-empty">
              <span className="empty-radar" aria-hidden="true">◎</span>
              <strong>Waiting for geolocated field data</strong>
                <span>Map points appear when geolocated field observations are available.</span>
            </div>
          )}
          <div className="map-caption">
            <span>Risk intensity at latest reported positions</span>
            <span>Circle size represents score · locations use reported GPS coordinates</span>
          </div>
        </article>

        <article className="panel risk-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">FORECASTS</p>
              <h2>Zone risk</h2>
            </div>
            <span className="count-pill">{areas.length} areas</span>
          </div>
          <div className="hazard-filter" role="group" aria-label="Forecast hazard">
            {hazardFilters.map(({ id, label }) => (
              <button type="button" key={id} aria-pressed={hazardFilter === id} onClick={() => setHazardFilter(id)}>
                {label}
              </button>
            ))}
          </div>
          {areas.length ? (
            <div className="risk-list">
              {areas.map(({ zone_id: zoneId, label }) => {
                const area = forecastsByZone.get(zoneId);
                const peak = area?.forecasts.length ? Math.max(...area.forecasts.map((risk) => risk.score)) : null;
                const tone = peak === null ? "unavailable" : riskTone(peak);
                return (
                  <button
                    type="button"
                    className={`risk-row ${activeZone === zoneId ? "selected" : ""}`}
                    key={zoneId}
                    aria-pressed={activeZone === zoneId}
                    onClick={() => setSelectedZone(zoneId)}
                  >
                    <span className={`risk-bullet ${tone}`} />
                    <span className="risk-row-main">
                      <strong>{label}</strong>
                      <small>{hazardFilter === "landslide"
                        ? area?.landslide_evidence
                          ? area.landslide_evidence.soil_moisture_fraction === null ? "Rainfall + terrain" : "Rainfall + local soil + terrain"
                          : "Awaiting landslide inputs"
                        : forecastSource[area?.source ?? "awaiting_readings"]}</small>
                    </span>
                    <span className="risk-score-group">
                      {area?.forecasts.map((risk) => (
                        <span key={risk.hazard} className={`risk-score ${riskTone(risk.score)}`}>
                          {hazardFilter === "all" && <small>{risk.hazard}</small>}
                          {formatRiskScore(risk)}
                        </span>
                      ))}
                      {peak === null && <span className="risk-score unavailable">—</span>}
                    </span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="panel-empty">
              {riskError ? "Risk forecasts could not be loaded from the API." : "No forecasts are currently available for this region."}
            </div>
          )}
          {activeLabel && (
            <div className="zone-detail">
              <div className="detail-heading">{activeLabel}</div>
              {activeRisks.map((risk) => (
                <div className="hazard-detail" key={risk.hazard}>
                  <div className="hazard-label"><span>{risk.hazard}</span><strong>{formatRiskScore(risk)}</strong></div>
                  <div className="progress-track"><span style={{ width: `${risk.score * 100}%`, background: riskColor(risk.score) }} /></div>
                  <small>{risk.hazard === "landslide" ? "Simulation risk index" : `${risk.horizon_hours}h horizon`} · {risk.model_version} · {formatTime(risk.timestamp)}</small>
                  {risk.hazard === "landslide" && activeArea?.landslide_evidence && (
                    <LandslideInputs evidence={activeArea.landslide_evidence} />
                  )}
                </div>
              ))}
              {activeArea?.source === "shared_rainfall" && hazardFilter !== "landslide" && (
                <p className="forecast-note">The flood forecast uses the valley’s latest rainfall and baseline soil and water values.</p>
              )}
              {!activeRisks.length && (
                <p className="forecast-note">{riskError ? "Forecasts are temporarily unavailable."
                  : hazardFilter === "landslide" && regionId !== "darjeeling-live" ? "Landslide analysis is available for the Darjeeling Highlands terrain."
                    : "A forecast will appear when sensor readings arrive."}</p>
              )}
            </div>
          )}
        </article>
      </section>

      <section className="lower-grid">
        <article className="panel alerts-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">RESPONSE QUEUE</p>
              <h2>Active alerts</h2>
            </div>
            <span className={`count-pill ${openAlerts.length ? "count-alert" : ""}`}>{openAlerts.length} open</span>
          </div>
          {alerts.length ? (
            <div className="alerts-list">
              {alerts.map((alert) => (
                <div className="alert-row" key={alert.id}>
                  <span className={`severity-bar ${alert.severity.toLowerCase()}`} />
                  <div className="alert-content">
                    <div className="alert-title">
                      <strong>{alert.hazard.replaceAll("_", " ")}</strong>
                      <span className={`severity-label ${alert.severity.toLowerCase()}`}>{alert.severity}</span>
                      {alert.verified && <span className="verified-tag">VERIFIED</span>}
                    </div>
                    <p>{alert.message || "No additional incident details."}</p>
                    <div className="alert-meta">
                      <span>{alert.zone_id}</span><span>{formatTime(alert.updated_at)}</span>
                      <span className="alert-state">{alert.status.replaceAll("_", " ")}</span>
                    </div>
                  </div>
                  {alert.status === "open" && (
                    <button
                      type="button"
                      className="ack-button"
                      onClick={() => void acknowledge(alert)}
                      disabled={acknowledging === alert.id}
                    >
                      {acknowledging === alert.id ? "Saving…" : "Acknowledge"}
                    </button>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div className="panel-empty roomy">
              {alertsError ? "Alert data is unavailable until the API responds." : "No alerts have been reported for this region."}
            </div>
          )}
        </article>

        <article className="panel history-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">FIELD RECORD</p>
              <h2>Observation history</h2>
            </div>
            {areas.length > 0 && (
              <select
                value={activeZone}
                onChange={(event) => setSelectedZone(event.target.value)}
                aria-label="Observation history zone"
              >
                {areas.map((area) => <option value={area.zone_id} key={area.zone_id}>{area.label}</option>)}
              </select>
            )}
          </div>
          <div className="history-subhead">
            {activeLabel || "No zone selected"}
            <span>{activeObservations.length ? `${activeObservations.length} observations` : ""}</span>
          </div>
          {activeObservations.length ? (
            <div className="history-list">
              {[...activeObservations]
                .sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime())
                .slice(0, 8)
                .map((observation) => (
                  <div className="history-item" key={observation.id}>
                    <span className="history-node" />
                    <div>
                      <div className="history-title">
                        <strong>{observation.sensor.replaceAll("_", " ")}</strong>
                        <time>{formatTime(observation.timestamp)}</time>
                      </div>
                      <p>{readingSummary(observation.readings) || "Position report · no scalar readings"}</p>
                      <small>{observation.position.lat.toFixed(5)}, {observation.position.lon.toFixed(5)}</small>
                    </div>
                  </div>
                ))}
            </div>
          ) : (
            <div className="panel-empty roomy">
              {activeZone ? "The drone has yet to send observations from this area." : "Select a monitoring area to see its observations."}
            </div>
          )}
          <div className="history-foot">History is loaded from the region observation endpoint.</div>
        </article>
      </section>

      <section className="panel anomaly-panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">CHANGE DETECTION</p>
            <h2>Recent zone anomalies</h2>
          </div>
          <span className="count-pill">{anomalies.length} events</span>
        </div>
        {anomalies.length ? (
          <div className="anomaly-list">
            {[...anomalies]
              .sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime())
              .slice(0, 8)
              .map((anomaly, index) => (
                <div className="anomaly-row" key={`${anomaly.zone_id}-${anomaly.metric}-${anomaly.method}-${anomaly.timestamp}-${index}`}>
                  <span className="anomaly-mark" />
                  <div>
                    <strong>{anomaly.metric.replaceAll("_", " ")}</strong>
                    <small>{anomaly.zone_id} · {anomaly.method} · score {anomaly.score.toFixed(2)}</small>
                  </div>
                  <time>{formatTime(anomaly.timestamp)}</time>
                </div>
              ))}
          </div>
        ) : (
          <div className="panel-empty">
            {anomaliesError ? "Anomaly data could not be loaded." : "No unusual changes reported in the available history."}
          </div>
        )}
      </section>

      <footer className="footer">
        <span>AEROSENTINEL <i>·</i> LOCAL OPERATIONS CONSOLE</span>
        <span>{lastRefresh ? `Last checked ${lastRefresh.toLocaleTimeString()} · ` : ""}Regional ingestion feed</span>
      </footer>
    </main>
  );
}
