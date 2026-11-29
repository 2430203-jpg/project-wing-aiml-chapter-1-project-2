import { useEffect, useMemo, useState } from "react";
import { Circle, MapContainer, TileLayer, Tooltip } from "react-leaflet";

type Alert = {
  id: string;
  zone_id: string;
  hazard: string;
  severity: string;
  verified: boolean;
  message: string;
  status: string;
  updated_at: string;
};

type Risk = {
  zone_id: string;
  hazard: string;
  score: number;
};

const API = "/api";

export default function App() {
  const [regionId, setRegionId] = useState("region-001");
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [risks, setRisks] = useState<Risk[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    const load = async () => {
      try {
        const [alertRows, riskRows] = await Promise.all([
          fetch(`${API}/regions/${regionId}/alerts`).then((r) => r.json()),
          fetch(`${API}/regions/${regionId}/risk`).then((r) => r.json()),
        ]);
        setAlerts(alertRows);
        setRisks(riskRows);
        setError("");
      } catch {
        setError("API unavailable");
      }
    };
    void load();
    const timer = window.setInterval(load, 10_000);
    return () => window.clearInterval(timer);
  }, [regionId]);

  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${window.location.host}/api/ws/alerts`);
    socket.onmessage = (event) => {
      const alert = JSON.parse(event.data) as Alert;
      setAlerts((current) => [alert, ...current.filter((row) => row.id !== alert.id)]);
    };
    socket.onerror = () => setError("Live alert stream unavailable");
    return () => socket.close();
  }, []);

  const highestRisk = useMemo(
    () => risks.reduce<Risk | null>((highest, risk) =>
      !highest || risk.score > highest.score ? risk : highest, null),
    [risks],
  );

  return (
    <main>
      <header>
        <div>
          <p className="eyebrow">DISASTER INTELLIGENCE</p>
          <h1>AeroSentinel</h1>
        </div>
        <label>
          Region
          <input value={regionId} onChange={(event) => setRegionId(event.target.value)} />
        </label>
      </header>

      {error && <div className="status error">{error}</div>}

      <section className="grid">
        <article className="map-card">
          <MapContainer center={[22.5045, 88.3045]} zoom={13} scrollWheelZoom>
            <TileLayer
              attribution="&copy; OpenStreetMap contributors"
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
            {risks.map((risk) => (
              <Circle
                key={`${risk.zone_id}:${risk.hazard}`}
                center={[22.5045 + risks.indexOf(risk) * 0.002, 88.3045]}
                radius={250 + risk.score * 900}
                pathOptions={{
                  color: risk.score >= 0.7 ? "#ef4444" : risk.score >= 0.4 ? "#f59e0b" : "#38bdf8",
                  fillOpacity: 0.25,
                }}
              >
                <Tooltip>{risk.hazard}: {(risk.score * 100).toFixed(0)}%</Tooltip>
              </Circle>
            ))}
          </MapContainer>
        </article>

        <aside>
          <article className="panel">
            <p className="eyebrow">CURRENT RISK</p>
            <strong>{highestRisk ? `${(highestRisk.score * 100).toFixed(0)}%` : "--"}</strong>
            <span>{highestRisk?.hazard ?? "No forecast"}</span>
          </article>

          <article className="panel alerts">
            <p className="eyebrow">ALERT TIMELINE</p>
            {alerts.length === 0 ? (
              <div className="empty">No active alerts</div>
            ) : (
              alerts.map((alert) => (
                <div className="alert" key={alert.id}>
                  <span className={`badge ${alert.severity}`}>{alert.severity}</span>
                  <div>
                    <strong>{alert.hazard}</strong>
                    <p>{alert.message}</p>
                    <small>{new Date(alert.updated_at).toLocaleString()}</small>
                  </div>
                </div>
              ))
            )}
          </article>
        </aside>
      </section>
    </main>
  );
}
