import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  TileLayer,
  Tooltip,
} from "react-leaflet";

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
  const response = await fetch(url, init);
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

function readingSummary(readings: Record<string, number>) {
  const entries = Object.entries(readings).slice(0, 3);
  return entries
    .map(([key, value]) => `${key.replaceAll("_", " ")} ${value.toFixed(2)}`)
    .join(" · ");
}

export default function App() {
  const [regionInput, setRegionInput] = useState("region-001");
  const [regionId, setRegionId] = useState("region-001");
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [risks, setRisks] = useState<Risk[]>([]);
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

  const zoneIds = useMemo(
    () => [...new Set(risks.map((risk) => risk.zone_id))].sort(),
    [risks],
  );
  const activeZone = zoneIds.includes(selectedZone)
    ? selectedZone
    : (zoneIds[0] ?? "");
  const activeObservations = observationsByZone[activeZone] ?? [];
  const activeRisks = risks.filter((risk) => risk.zone_id === activeZone);
  const highestRisk = useMemo(
    () => risks.reduce((highest, risk) => Math.max(highest, risk.score), 0),
    [risks],
  );
  const openAlerts = alerts.filter((alert) => alert.status === "open");
  const allObservations = useMemo(
    () => Object.values(observationsByZone).flat(),
    [observationsByZone],
  );

  const refresh = useCallback(async () => {
    setRefreshing(true);
    const errors: string[] = [];

    const [healthResult, alertResult, riskResult, anomalyResult] = await Promise.allSettled([
      getJson<{ status: string }>(`${API}/health`),
      getJson<Alert[]>(`${API}/regions/${encodeURIComponent(regionId)}/alerts`),
      getJson<Risk[]>(`${API}/regions/${encodeURIComponent(regionId)}/risk`),
      getJson<Anomaly[]>(`${API}/regions/${encodeURIComponent(regionId)}/anomalies`),
    ]);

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
      const nextRisks = riskResult.value;
      setRisks(nextRisks);
      const zones = [...new Set(nextRisks.map((risk) => risk.zone_id))];
      const observations = await Promise.all(
        zones.map(async (zoneId) => {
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
      setObservationsByZone(Object.fromEntries(observations));
    } else {
      setRiskError(true);
      errors.push(
        `Risk: ${riskResult.reason instanceof Error ? riskResult.reason.message : "request failed"}`,
      );
      setRisks([]);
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
    return () => window.clearInterval(timer);
  }, [refresh]);

  useEffect(() => {
    setStreamState("connecting");
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(
      `${protocol}//${window.location.host}${API}/ws/alerts`,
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
    return () => socket.close();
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
    return zoneIds.flatMap((zoneId) => {
      const zoneRisks = risks.filter((risk) => risk.zone_id === zoneId);
      const rows = observationsByZone[zoneId] ?? [];
      if (!rows.length) return [];
      const latestObservation = rows.reduce((latest, row) =>
        new Date(row.timestamp).getTime() > new Date(latest.timestamp).getTime()
          ? row
          : latest,
      );
      return [{
        zoneId,
        risks: zoneRisks,
        score: Math.max(...zoneRisks.map((risk) => risk.score)),
        position: latestObservation.position,
      }];
    });
  }, [observationsByZone, risks, zoneIds]);
  const mapCenter = mapPoints[0]?.position;
  const selectedTrack = [...activeObservations]
    .sort(
      (a, b) =>
        new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime(),
    )
    .map((row) => [row.position.lat, row.position.lon] as [number, number]);

  const submitRegion = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const nextRegion = regionInput.trim();
    if (nextRegion && nextRegion !== regionId) {
      setRegionId(nextRegion);
      setSelectedZone("");
      setAlerts([]);
      setRisks([]);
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
        <form className="region-form" onSubmit={submitRegion}>
          <label htmlFor="region-input">Monitoring region</label>
          <div className="region-control">
            <input
              id="region-input"
              value={regionInput}
              onChange={(event) => setRegionInput(event.target.value)}
              aria-label="Region ID"
            />
            <button type="submit" className="region-button">Open region</button>
          </div>
        </form>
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
            Live risk, field observations, and incident response in one view.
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
          <div className="metric-value">{risks.length ? `${Math.round(highestRisk * 100)}%` : "—"}</div>
          <div className="metric-foot">{risks.length ? `${risks.length} hazard forecasts across ${zoneIds.length} zones` : "No risk forecast returned"}</div>
          <div className="metric-accent" style={{ background: risks.length ? riskColor(highestRisk) : undefined }} />
        </article>
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon alert-icon">!</span><span>Open incidents</span></div>
          <div className="metric-value">{alerts.length ? openAlerts.length.toString().padStart(2, "0") : "—"}</div>
          <div className="metric-foot">{alerts.length ? `${alerts.length - openAlerts.length} acknowledged or resolved` : "No alert records returned"}</div>
          <div className="metric-accent amber" />
        </article>
        <article className="metric-card">
          <div className="metric-heading"><span className="metric-icon zone-icon">◎</span><span>Monitored zones</span></div>
          <div className="metric-value">{risks.length ? zoneIds.length.toString().padStart(2, "0") : "—"}</div>
          <div className="metric-foot">{risks.length ? `${allObservations.length} recorded observations` : "Zones are reported with risk data"}</div>
          <div className="metric-accent green" />
        </article>
        <article className="metric-card drone-card">
          <div className="metric-heading"><span className="metric-icon drone-icon">✦</span><span>Drone fleet</span></div>
          <div className="metric-value unavailable">Unavailable</div>
          <div className="metric-foot">Live vehicle state is not exposed by this API</div>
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
              key={regionId}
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
              {mapPoints.map(({ zoneId, risks: zoneRisks, score, position }) => (
                <CircleMarker
                  key={zoneId}
                  center={[position.lat, position.lon]}
                  radius={7 + score * 11}
                  pathOptions={{
                    color: riskColor(score),
                    fillColor: riskColor(score),
                    fillOpacity: 0.24,
                    weight: 2,
                  }}
                >
                  <Tooltip>
                    <strong>{zoneId}</strong><br />
                    {zoneRisks.map((risk) => `${risk.hazard} ${Math.round(risk.score * 100)}%`).join(" · ")}<br />
                    Last reported position
                  </Tooltip>
                </CircleMarker>
              ))}
            </MapContainer>
          ) : (
            <div className="map-empty">
              <span className="empty-radar" aria-hidden="true">◎</span>
              <strong>Waiting for geolocated field data</strong>
              <span>Risk scores do not include coordinates. Map points appear only when real observations are available.</span>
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
            <span className="count-pill">{risks.length ? risks.length : "—"} scores</span>
          </div>
          {risks.length ? (
            <div className="risk-list">
              {zoneIds.map((zoneId) => {
                const zoneRisks = risks.filter((risk) => risk.zone_id === zoneId);
                const peak = Math.max(...zoneRisks.map((risk) => risk.score));
                return (
                  <button
                    type="button"
                    className={`risk-row ${activeZone === zoneId ? "selected" : ""}`}
                    key={zoneId}
                    onClick={() => setSelectedZone(zoneId)}
                  >
                    <span className={`risk-bullet ${riskTone(peak)}`} />
                    <span className="risk-row-main">
                      <strong>{zoneId.split("/").at(-1)}</strong>
                      <small>{zoneRisks.map((risk) => risk.hazard).join(" · ")}</small>
                    </span>
                    <span className={`risk-score ${riskTone(peak)}`}>{Math.round(peak * 100)}%</span>
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="panel-empty">
              {riskError ? "Risk forecasts could not be loaded from the API." : "No forecasts are currently available for this region."}
            </div>
          )}
          {activeRisks.length > 0 && (
            <div className="zone-detail">
              <div className="detail-heading">{activeZone}</div>
              {activeRisks.map((risk) => (
                <div className="hazard-detail" key={risk.hazard}>
                  <div className="hazard-label"><span>{risk.hazard}</span><strong>{Math.round(risk.score * 100)}%</strong></div>
                  <div className="progress-track"><span style={{ width: `${risk.score * 100}%`, background: riskColor(risk.score) }} /></div>
                  <small>{risk.horizon_hours}h horizon · {risk.model_version}</small>
                </div>
              ))}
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
            {zoneIds.length > 0 && (
              <select
                value={activeZone}
                onChange={(event) => setSelectedZone(event.target.value)}
                aria-label="Observation history zone"
              >
                {zoneIds.map((zoneId) => <option value={zoneId} key={zoneId}>{zoneId.split("/").at(-1)}</option>)}
              </select>
            )}
          </div>
          <div className="history-subhead">
            {activeZone || "No zone selected"}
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
                      <small>{observation.position.lat.toFixed(5)}, {observation.position.lon.toFixed(5)} · {observation.position.alt_m.toFixed(0)} m AGL</small>
                    </div>
                  </div>
                ))}
            </div>
          ) : (
            <div className="panel-empty roomy">
              {activeZone ? "No observations returned for this zone." : "Historical observations require a zone from the risk feed."}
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
        <span>{lastRefresh ? `Last checked ${lastRefresh.toLocaleTimeString()} · ` : ""}Drone telemetry endpoint not available</span>
      </footer>
    </main>
  );
}
