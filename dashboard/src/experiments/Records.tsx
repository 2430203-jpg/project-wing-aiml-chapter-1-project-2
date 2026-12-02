import { memo, useEffect, useMemo, useState } from "react";
import {
  API, defaultPlan, downloadJson, flightAltitude, id, issue, label, simulatorName, terminal, useResource, utc, write, type Benchmark, type BenchmarkDetail,
  type Command, type Incident, type Plan, type ReplayData, type Run, type Scenario, type TimelineEvent,
} from "./api";
import { HealthTable, MissionMap, RunSelect, Status } from "./common";
import { CommandList, ModelFields } from "./Missions";
import { indexReplay, knownCount, latestAt, scrubberPosition, scrubberTime } from "./replayTimeline";
import { replayLink } from "./replayLink";

const FlightMap = memo(MissionMap);
const eventIsIncident = (event: TimelineEvent) => ["incident", "incident_acknowledged"].includes(event.kind);
const observationUnits: Record<string, string> = {
  water_depth_m: "m", rainfall_mm_per_hour: "mm/h", soil_moisture_fraction: "fraction",
  air_temperature_c: "°C", wind_speed_mps: "m/s", visibility_m: "m", surface_temp_c: "°C", fire_area_m2: "m²",
  ambient_air_c: "°C", rain_mm_hr: "mm/h",
};

function Frame({ uri, alt }: { uri: string; alt: string }) {
  if (!/^\/media\/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$/.test(uri)) return <span>Frame is outside local media storage.</span>;
  return <img className="evidence-frame" src={`/api${uri}`} alt={alt} loading="lazy" />;
}

export function Incidents({ runs, runId, setRunId }: { runs: Run[]; runId: string; setRunId: (value: string) => void }) {
  const run = runs.find((item) => item.id === runId);
  const resource = useResource<{ events: TimelineEvent[] }>(runId ? `/runs/${runId}/incidents` : null,
    run && !terminal(run.status) ? 2500 : 0);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [attempt, setAttempt] = useState<{ key: string; id: string } | null>(null);
  const events = resource.data?.events ?? [];
  const grouped = new Map<string, Incident>();
  for (const event of events.filter(eventIsIncident)) {
    const item = event.data as Incident;
    grouped.set(item.alert.id, item);
  }
  const incident = grouped.get(selected) ?? grouped.values().next().value;
  const timeline = incident ? events.filter((event) => {
    if (eventIsIncident(event)) return (event.data as Incident).alert.id === incident.alert.id;
    if (event.kind === "investigation") return (event.data as { incident_id: string }).incident_id === incident.alert.id;
    return event.kind === "command" && (event.data as Command).command.incident_id === incident.alert.id;
  }) : [];
  const act = async (action: "acknowledge" | "investigate") => {
    if (!run || !incident) return;
    setPending(true); setError("");
    try {
      if (action === "acknowledge") await write(`/runs/${runId}/incidents/${incident.alert.id}/acknowledge`, {});
      else {
        const key = JSON.stringify([runId, incident.alert.id, incident.location]);
        const next = attempt?.key === key ? attempt : { key, id: id("cmd") };
        setAttempt(next);
        await issue(run, "investigate", incident.location, incident.alert.id, next.id);
        setAttempt(null);
      }
      resource.reload();
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setPending(false); }
  };
  return <div className="mission-stack">
    <section className="mission-panel mission-actions">
      <RunSelect runs={runs} value={runId} onChange={(value) => { setRunId(value); setSelected(""); setError(""); }} />
      {!!grouped.size && <label>Incident<select value={incident?.alert.id ?? ""} onChange={(e) => setSelected(e.target.value)}>
        {[...grouped.values()].map((item) => <option key={item.alert.id} value={item.alert.id}>
          {label(item.alert.hazard)} · {item.alert.zone_id} · {item.alert.status}</option>)}
      </select></label>}
    </section>
    <Status error={error || resource.error} loading={resource.loading}
      empty={resource.loading || incident ? undefined : runId ? "No incidents were detected for this run." : "Choose a run to inspect its incidents."} />
    {incident && run && <>
      <section className="mission-panel mission-stack">
        <div className="mission-actions"><h2>{label(incident.alert.hazard)}</h2><span className="source-tag">{incident.alert.status}</span>
          <span>{incident.alert.verified ? "Verified during investigation" : "Awaiting verification"}</span></div>
        <p>{incident.explanation}</p>
        <p>{incident.alert.zone_id} · first capture {utc(incident.first_observed_at)} · latest capture {utc(incident.last_observed_at)}</p>
        <p>Detector {incident.detection.model_version} · configured risk model {incident.risk_model_version} · evidence {incident.observation_id}</p>
        {incident.measurement && <p>{label(incident.measurement.metric)} {incident.measurement.value.toFixed(3)} {incident.measurement.unit}</p>}
        <MissionMap scenario={run.scenario} target={incident.location} />
        {incident.image_uri ? <Frame uri={incident.image_uri} alt="Recorded incident evidence" /> : <p className="muted">No camera frame was recorded for this evidence.</p>}
        <div className="mission-actions">
          <button disabled={pending || incident.alert.status === "acknowledged"} onClick={() => void act("acknowledge")}>Acknowledge incident</button>
          <button disabled={pending || run.status !== "running"} onClick={() => void act("investigate")}>Request investigation</button>
        </div>
        <h2>Sensor health at decision time</h2><HealthTable health={incident.health} />
      </section>
      <section className="mission-panel"><h2>Evidence timeline</h2>
        <ol className="event-list">{timeline.map((event) => {
          const data = event.data as { explanation?: string; outcome?: string; state?: string; reason?: string;
            observation_id?: string; verification?: string };
          return <li key={event.id}><time>{event.sim_s} simulated s</time> · {label(event.kind)} ·
            {" "}{[data.explanation, data.outcome, data.verification && label(data.verification), data.state,
              data.reason, data.observation_id].filter(Boolean).join(" · ")}</li>;
        })}</ol>
      </section>
    </>}
  </div>;
}

export function Replay({ runs, runId, setRunId, initialSeconds, reloadRuns }: {
  runs: Run[]; runId: string; setRunId: (value: string) => void; initialSeconds: number | null; reloadRuns: () => void;
}) {
  const [seconds, setSeconds] = useState(initialSeconds);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(10);
  const run = runs.find((item) => item.id === runId);
  const replay = useResource<ReplayData>(runId ? `/runs/${runId}/replay` : null);
  const duration = replay.data?.duration_s ?? 0;
  const currentTime = Math.min(seconds ?? duration, duration);
  const scrubber = scrubberPosition(currentTime, duration);
  const finished = currentTime >= duration;
  useEffect(() => {
    if (!playing || finished) return;
    let previous = performance.now();
    const timer = window.setInterval(() => {
      const now = performance.now();
      const elapsed = (now - previous) / 1000;
      previous = now;
      setSeconds((current) => Math.min(duration, (current ?? 0) + speed * elapsed));
    }, 250);
    return () => window.clearInterval(timer);
  }, [duration, finished, playing, speed]);
  const timeline = useMemo(() => indexReplay(replay.data), [replay.data]);
  const count = knownCount(timeline.flight, currentTime);
  const latest = timeline.flight[count - 1]?.value;
  const path = useMemo(() => timeline.positions.slice(0, count), [timeline, count]);
  const planned = timeline.routes[knownCount(timeline.routes, currentTime) - 1]?.value;
  const readings = latestAt(timeline.readings, currentTime);
  const incidents = latestAt(timeline.incidents, currentTime);
  const commands = latestAt(timeline.commands, currentTime);
  const markerCount = knownCount(timeline.markers, currentTime);
  const markers = timeline.markers.slice(Math.max(0, markerCount - 25), markerCount);
  const snapshotStatus = timeline.status ?? run?.status;
  const refresh = () => {
    setPlaying(false);
    if (finished) setSeconds(null);
    replay.reload();
    reloadRuns();
  };
  return <div className="mission-stack">
    <section className="mission-panel mission-stack">
      <div className="mission-actions">
        <RunSelect runs={runs} value={runId} onChange={setRunId} />
        {run && <span className="source-tag">Recorded {simulatorName(run.simulator)} flight</span>}
        <button disabled={!runId} onClick={refresh}>Refresh recording</button>
      </div>
      <Status error={replay.error} loading={replay.loading} empty={runId ? undefined : "Choose a run to open its recorded timeline."} />
      {run && replay.data && <>
        {snapshotStatus && <p className="muted" role="status">{terminal(snapshotStatus)
          ? `Flight ${snapshotStatus} · final recording`
          : `Recording snapshot · flight was ${snapshotStatus} at ${duration.toFixed(1)} simulated s. Refresh to load later flight data.`}</p>}
        <div className="mission-actions">
          <button disabled={!duration} onClick={() => {
            if (finished) setSeconds(0);
            setPlaying(finished || !playing);
          }}>{playing && !finished ? "Pause" : finished ? "Play from start" : "Play"}</button>
          <label>Playback speed<select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {[1, 2, 5, 10, 20].map((item) => <option key={item} value={item}>{item}×</option>)}</select></label>
          <span>{currentTime.toFixed(1)} of {duration.toFixed(1)} simulated s</span>
          <a className="report-link" href={replayLink(runId, currentTime)}>Link to this moment</a>
        </div>
        <label>Scrub time (simulated seconds)<input type="range" min={0} max={scrubber.max} step={1} value={scrubber.value}
          disabled={!duration} aria-valuetext={`${currentTime.toFixed(2)} of ${duration.toFixed(2)} simulated seconds`}
          onChange={(e) => { setPlaying(false); setSeconds(scrubberTime(e.target.valueAsNumber, duration)); }} /></label>
        <FlightMap scenario={run.scenario} planned={planned} path={path} position={latest?.position} />
        {latest && <p>{latest.battery_pct.toFixed(2)}% battery · {latest.distance_m.toFixed(1)} m flown · {flightAltitude(latest, run.simulator)}
          {" · "}{latest.position.lat.toFixed(6)}°, {latest.position.lon.toFixed(6)}° · {latest.risk_status}</p>}
        <div className="mission-actions">{markers.map(({ value: item }) => <button key={item.id} onClick={() => { setPlaying(false); setSeconds(item.sim_s); }}>
          {item.sim_s.toFixed(1)} s · {label(item.kind)}</button>)}</div>
      </>}
    </section>
    {replay.data && <div className="mission-columns">
      <section className="mission-panel mission-stack"><h2>Readings available at selected time</h2>
        {readings.length === 0 && <p className="muted">No sensor captures available at this time.</p>}
        {readings.map((item) => <div key={item.observation.id} className="record-row">
          <strong>{label(item.observation.sensor)}{item.observation.sensor === "thermal" && item.observation.image_uri && " · false colour"}</strong>
          <small>Captured {+item.capture_sim_s.toFixed(3)} s · available {+item.available_sim_s.toFixed(3)} s · received {utc(item.arrived_at)}</small>
          <p>{Object.entries(item.observation.readings).map(([key, value]) =>
            `${label(key)} ${value.toFixed(3)} ${observationUnits[key] ?? ""}`).join(" · ") || (item.observation.image_uri ? "" : "No measured value in this capture.")}</p>
          {item.observation.image_uri && <Frame uri={item.observation.image_uri} alt={`Recorded ${item.observation.sensor} frame`} />}
        </div>)}
        {latest && <HealthTable health={latest.health} />}
      </section>
      <section className="mission-panel mission-stack">
        <h2>Known incidents and commands</h2>
        {!incidents.length && <p className="muted">No incidents were known at this time.</p>}
        {incidents.map((item) => <p key={item.alert.id}>{label(item.alert.hazard)} · {item.alert.status} · {item.explanation}</p>)}
        {!!commands.length && <CommandList commands={commands} />}
      </section>
    </div>}
  </div>;
}

export function Experiments({ scenarios, runs, runId, setRunId }: {
  scenarios: Scenario[]; runs: Run[]; runId: string; setRunId: (value: string) => void;
}) {
  const [scenarioIds, setScenarioIds] = useState<string[]>([]);
  const [seeds, setSeeds] = useState("1001, 1002, 1003, 1004, 1005, 1006, 1007, 1008, 1009, 1010");
  const [first, setFirst] = useState(defaultPlan);
  const [second, setSecond] = useState<Plan>({ ...defaultPlan, strategy: "adaptive" });
  const [benchmarkId, setBenchmarkId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const benchmarks = useResource<Benchmark[]>("/benchmarks", 2500);
  const details = useResource<BenchmarkDetail>(benchmarkId ? `/benchmarks/${benchmarkId}` : null, 2500);
  const eligible = scenarios.filter((item) => item.evaluation_only);
  const detail = details.data;
  const compare = async () => {
    const [scenario, ...additional] = scenarioIds.flatMap((key) => eligible.filter((item) => item.id === key));
    if (!scenario) return;
    const values = seeds.split(",").map((item) => item.trim());
    if (values.some((item) => !/^\d+$/.test(item))) { setError("Enter comma-separated integer seeds."); return; }
    setError(""); setBusy(true);
    try {
      const result = await write<Benchmark>("/benchmarks", { scenario_id: scenario.id, scenario_revision: scenario.revision,
        additional_scenarios: additional.map(({ id, revision }) => ({ id, revision })),
        seeds: values.map(Number), plans: [first, second] });
      setBenchmarkId(result.id); benchmarks.reload();
    } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setBusy(false); }
  };
  return <div className="mission-stack">
    <section className="mission-panel mission-stack"><h2>Matched scenario comparison</h2>
      <p className="muted">Run both configurations against the same synthetic held-out seeds. Keep these scenario configurations out of training.</p>
      <div className="mission-fields">
        <fieldset><legend>Held-out scenarios</legend>{eligible.map((item) => <label className="mission-check" key={item.id}>
          <input type="checkbox" checked={scenarioIds.includes(item.id)} onChange={(e) => setScenarioIds((current) =>
            e.target.checked ? [...current, item.id] : current.filter((key) => key !== item.id))} />
          {item.name}</label>)}</fieldset>
        <label>Seeds<input value={seeds} onChange={(e) => setSeeds(e.target.value)} /></label>
      </div>
      {!eligible.length && <p className="muted">Save the held-out starter from Scenario Studio to enable comparison.</p>}
      <div className="mission-columns">
        {([[first, setFirst], [second, setSecond]] as const).map(([plan, setPlan], index) => <fieldset key={index}>
          <legend>Configuration {index + 1}</legend><div className="mission-fields">
            <label>Strategy<select value={plan.strategy} onChange={(e) => setPlan({ ...plan, strategy: e.target.value as typeof plan.strategy })}>
              <option value="fixed">Fixed</option><option value="adaptive">Adaptive</option></select></label>
            <ModelFields plan={plan} set={setPlan} />
            <label className="mission-check"><input type="checkbox" checked={plan.automatic_investigation}
              onChange={(e) => setPlan({ ...plan, automatic_investigation: e.target.checked })} />Automatic investigation</label>
          </div></fieldset>)}
      </div>
      <div><button className="primary" disabled={!scenarioIds.length || busy} onClick={() => void compare()}>Run comparison</button></div>
      <Status error={error || benchmarks.error} loading={benchmarks.loading} />
    </section>
    <section className="mission-panel mission-stack"><h2>Saved comparisons</h2>
      <label>Comparison<select value={benchmarkId} onChange={(e) => setBenchmarkId(e.target.value)}>
        <option value="">Choose a comparison</option>{(benchmarks.data ?? []).map((item) => <option key={item.id} value={item.id}>
          {item.scenario.name} · {item.status} · {item.id}</option>)}</select></label>
      <Status error={details.error} loading={details.loading} empty={!benchmarkId ? "Select a result to see metrics and per-seed variation." : undefined} />
      {detail && <>
        <p>{detail.benchmark.status} · {detail.benchmark.run_ids.length} runs · {detail.benchmark.seeds.length} seeds
          {" · "}{1 + (detail.benchmark.additional_scenarios?.length ?? 0)} scenario configurations</p>
        {detail.benchmark.failure && <p className="field-error">{detail.benchmark.failure}</p>}
        <p className="muted">{detail.matching}</p>
        {detail.variation.map((item) => <div key={item.plan_index}><h3>{label(item.strategy)} · {item.detector} · {item.risk_model}</h3>
          <p>{item.runs} runs · {item.failed_runs} failed</p>
          {item.totals && <p>{item.totals.matched_events} of {item.totals.truth_events} events matched · {item.totals.missed_events} missed ·
            {" "}{item.totals.false_alerts} of {item.totals.alerts} alerts unmatched</p>}
          <div className="table-scroll"><table><thead><tr><th>Metric</th><th>Sample count</th><th>Mean</th><th>Std. deviation</th></tr></thead>
            <tbody>{Object.entries(item.metrics).map(([metric, row]) => <tr key={metric}><th>{label(metric)}</th>
              <td>{row.n}</td><td>{row.mean?.toFixed(3) ?? "—"}</td><td>{row.sd?.toFixed(3) ?? "—"}</td></tr>)}</tbody></table></div>
        </div>)}
        {!!detail.benchmark.results.length && <details><summary>Per-seed results and missed events</summary>
          <div className="table-scroll"><table><thead><tr>{Object.keys(detail.benchmark.results[0]).map((key) => <th key={key}>{label(key)}</th>)}</tr></thead>
            <tbody>{detail.benchmark.results.map((row) => <tr key={row.run_id}>
              {Object.entries(row).map(([key, value]) => <td key={key}>{typeof value === "number" ? Number(value.toFixed(3)) : value ?? "—"}</td>)}
            </tr>)}</tbody></table></div></details>}
        <div><button onClick={() => downloadJson(`${benchmarkId}.json`, detail)}>Download comparison JSON</button></div>
      </>}
    </section>
    <section className="mission-panel mission-stack"><h2>Export experiment report</h2>
      <RunSelect runs={runs} value={runId} onChange={setRunId} />
      {runId && <div className="mission-actions">
        <a className="report-link" href={`${API}/runs/${runId}/report.html`}>Download portable HTML</a>
        <a className="report-link" href={`${API}/runs/${runId}/report.json`}>Download JSON</a>
      </div>}
    </section>
  </div>;
}
