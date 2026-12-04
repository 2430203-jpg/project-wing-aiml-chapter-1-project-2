import { useEffect } from "react";
import { CircleMarker, MapContainer, Polyline, Rectangle, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";
import { type Bounds, type Health, type Point, type Run, type Scenario, label, simulatorName, utc } from "./api";

export function FormNumber({ name, value, onChange, min, max, step = 1, error }: {
  name: string; value: number | null; onChange: (value: number | null) => void; min?: number; max?: number;
  step?: number | "any"; error?: string;
}) {
  return <label>{name}<input type="number" min={min} max={max} step={step} value={value ?? ""}
    aria-invalid={!!error} onChange={(event) => onChange(event.target.value === "" ? null : Number(event.target.value))} />
    {error && <small className="field-error">{error}</small>}</label>;
}

export function Status({ error, loading, empty }: { error?: string; loading?: boolean; empty?: string }) {
  return <>{error && <p className="field-error" role="alert">{error}</p>}
    {loading && <p role="status">Loading…</p>}{empty && !loading && <p className="muted">{empty}</p>}</>;
}

const latlon = (p: Point): [number, number] => [p.lat, p.lon];

function MapEvents({ bounds, onPick }: { bounds: Bounds; onPick?: (point: Point) => void }) {
  const map = useMap();
  useEffect(() => {
    if (bounds.south < bounds.north && bounds.west < bounds.east) {
      map.fitBounds([[bounds.south, bounds.west], [bounds.north, bounds.east]], { padding: [24, 24], maxZoom: 18 });
    }
  }, [map, bounds.south, bounds.west, bounds.north, bounds.east]);
  useMapEvents({ click: (event) => onPick?.({ lat: +event.latlng.lat.toFixed(7), lon: +event.latlng.lng.toFixed(7), alt_m: 0 }) });
  return null;
}

export function MissionMap({ scenario, planned = [], waypoints = [], path = [], position, home, target, showHazards = false, onPick }: {
  scenario: Scenario; planned?: Point[]; waypoints?: Point[]; path?: Point[]; position?: Point; home?: Point; target?: Point;
  showHazards?: boolean; onPick?: (point: Point) => void;
}) {
  const b = scenario.bounds;
  const rows = Math.min(5, Math.max(1, scenario.zone_rows));
  const cols = Math.min(5, Math.max(1, scenario.zone_cols));
  const h = (b.north - b.south) / rows, w = (b.east - b.west) / cols;
  const valid = [b.south, b.north, b.west, b.east].every(Number.isFinite) && h > 0 && w > 0;
  if (!valid) return <p>Enter ordered bounds to preview the map.</p>;
  return <MapContainer className="mission-map" center={[(b.south + b.north) / 2, (b.west + b.east) / 2]} zoom={15}>
    <TileLayer attribution='&copy; OpenStreetMap contributors' url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
    <MapEvents bounds={b} onPick={onPick} />
    {Array.from({ length: rows * cols }, (_, index) => {
      const i = Math.floor(index / cols), j = index % cols, key = `z-${i}${j}`;
      return <Rectangle key={key} interactive={false}
        bounds={[[b.south + i * h, b.west + j * w], [b.south + (i + 1) * h, b.west + (j + 1) * w]]}
        pathOptions={{ color: "#478abd", weight: 1, fillOpacity: showHazards && scenario.hazard_zones.includes(key) ? .22 : .035 }} />;
    })}
    {showHazards && scenario.hazards.map((hazard, index) => <CircleMarker key={index} center={latlon(hazard.location)}
      radius={8} pathOptions={{ color: hazard.kind === "fire" ? "#fb7185" : "#53a8f5", fillOpacity: .9 }}>
      <Tooltip>{label(hazard.kind)} · trigger +{hazard.trigger_s} s</Tooltip>
    </CircleMarker>)}
    {planned.length > 1 && <Polyline positions={planned.map(latlon)} interactive={false} pathOptions={{ color: "#60a5fa", dashArray: "6 6" }} />}
    {path.length > 0 && <Polyline positions={path.map(latlon)} pathOptions={{ color: "#34d399" }} />}
    {home && <CircleMarker center={latlon(home)} radius={9} pathOptions={{ color: "#d8c2ff", fillOpacity: .15 }}><Tooltip>Dock</Tooltip></CircleMarker>}
    {waypoints.map((point, index) => <CircleMarker key={index} center={latlon(point)} radius={5}
      pathOptions={{ color: "#60a5fa", fillOpacity: .9 }}>
      <Tooltip permanent={waypoints.length <= 20} direction="top">{index + 1}</Tooltip>
    </CircleMarker>)}
    {position && <CircleMarker center={latlon(position)} radius={7} pathOptions={{ color: "#34d399" }}><Tooltip>Drone</Tooltip></CircleMarker>}
    {target && <CircleMarker center={latlon(target)} radius={7} pathOptions={{ color: "#fbbf24" }}><Tooltip>Investigation target</Tooltip></CircleMarker>}
  </MapContainer>;
}

export function HealthTable({ health }: { health: Health[] }) {
  return <div className="table-scroll"><table><thead><tr><th>Sensor</th><th>Status</th><th>Cadence</th>
    <th>Last capture</th><th>Missing / due</th><th>Dropouts</th><th>Invalid</th><th>Reason</th></tr></thead>
    <tbody>{health.map((item) => <tr key={item.sensor}><th>{label(item.sensor)}</th>
      <td className={`health-${item.status}`}>{item.status}</td><td>{item.expected_interval_s} s</td>
      <td>{item.last_capture_at ? utc(item.last_capture_at) : "—"}</td>
      <td>{item.missing} / {item.expected}</td><td>{item.dropout}</td><td>{item.invalid}</td><td>{item.reason}</td></tr>)}</tbody></table></div>;
}

export function RunSelect({ runs, value, onChange }: { runs: Run[]; value: string; onChange: (id: string) => void }) {
  return <label>Recorded run<select value={value} onChange={(event) => onChange(event.target.value)}>
    <option value="">Choose a run</option>{runs.map((run) =>
      <option key={run.id} value={run.id}>{run.scenario.name} · {simulatorName(run.simulator)} · {run.status} · {run.id}</option>)}
  </select></label>;
}
