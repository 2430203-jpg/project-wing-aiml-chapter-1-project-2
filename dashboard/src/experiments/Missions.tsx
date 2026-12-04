import { useEffect, useState, type Dispatch, type FormEvent, type SetStateAction } from "react";
import { flightAltitude, id, issue, label, simulatorName, terminal, useResource, utc, write, type Bounds, type Capabilities, type Command, type LiveData, type Plan, type Point, type Route, type Run, type Scenario, type Simulator } from "./api";
import { FormNumber, HealthTable, MissionMap, RunSelect, Status } from "./common";
import { replayLink } from "./replayLink";

export function ModelFields({ plan, set, native = false }: { plan: Plan; set: (plan: Plan) => void; native?: boolean }) {
  return <>
    <label>Detector<select disabled={native} value={plan.detector} onChange={(e) => set({ ...plan, detector: e.target.value as Plan["detector"] })}>
      <option value="threshold">Threshold</option><option value="yolo">YOLO (requires RGB frames)</option></select></label>
    <label>Risk model<select disabled={native} value={plan.risk_model} onChange={(e) => set({ ...plan, risk_model: e.target.value as Plan["risk_model"] })}>
      <option value="baseline">Baseline</option><option value="lstm">LSTM (requires a compatible checkpoint)</option></select></label>
  </>;
}

export function CommandList({ commands }: { commands: Command[] }) {
  return <div className="table-scroll"><table><thead><tr><th>Action / command ID</th><th>State</th><th>Reason</th><th>Updated (UTC)</th></tr></thead>
    <tbody>{commands.map((item) => <tr key={item.command.id}>
      <th>{label(item.command.action)}<small className="command-id">{item.command.id}</small></th><td className={`ack-${item.state}`}>{item.state}</td>
      <td>{item.reason || "Waiting for the controller"}</td><td>{utc(item.updated_at)}</td>
    </tr>)}</tbody></table></div>;
}

function inMissionBounds(point: Point, bounds: Bounds) {
  return point.lat >= bounds.south && point.lat <= bounds.north && point.lon >= bounds.west && point.lon <= bounds.east;
}

function centerOf(bounds: Bounds): Point {
  return { lat: (bounds.north + bounds.south) / 2, lon: (bounds.east + bounds.west) / 2, alt_m: 0 };
}

const MAX_WAYPOINTS = 500;

export function Missions({ scenarios, scenarioId, setScenarioId, plan, setPlan, simulator, setSimulator, runs, runId, setRunId, reloadRuns }: {
  scenarios: Scenario[]; scenarioId: string; setScenarioId: (id: string) => void; runs: Run[];
  plan: Plan; setPlan: Dispatch<SetStateAction<Plan>>; simulator: Simulator; setSimulator: (simulator: Simulator) => void;
  runId: string; setRunId: (id: string) => void; reloadRuns: () => void;
}) {
  const [preview, setPreview] = useState<{ key: string; route?: Route; error?: string } | null>(null);
  const [previewRevision, setPreviewRevision] = useState(0);
  const [waypointError, setWaypointError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [target, setTarget] = useState<Point | undefined>();
  const [attempt, setAttempt] = useState<{ key: string; id: string; plan: Plan } | null>(null);
  const [commandAttempt, setCommandAttempt] = useState<{ key: string; id: string } | null>(null);
  const [submitted, setSubmitted] = useState<Command | null>(null);
  const scenario = scenarios.find((item) => item.id === scenarioId);
  const capabilities = useResource<Capabilities>(simulator === "unreal" ? "/capabilities" : null, 2500);
  const bridge = capabilities.data?.unreal;
  const native = simulator === "unreal";
  const home = native ? bridge?.home : null;
  const homeOutside = scenario && home && !inMissionBounds(home, scenario.bounds);
  const validWaypoints = scenario ? plan.waypoints.filter((point) => inMissionBounds(point, scenario.bounds)) : [];
  const invalidWaypoints = validWaypoints.length !== plan.waypoints.length;
  const canPreview = Boolean(scenario && !invalidWaypoints && (!native || (home && !homeOutside && !capabilities.error)));
  const live = useResource<LiveData>(runId ? `/runs/${runId}/telemetry` : null, 1400);
  const telemetry = live.data?.telemetry?.data;
  const run = live.data?.run;
  const configKey = JSON.stringify([scenarioId, scenario?.revision, simulator, home, plan]);
  const previewKey = JSON.stringify([configKey, previewRevision]);
  const currentPreview = canPreview && preview?.key === previewKey ? preview : null;
  const freshRoute = currentPreview?.route;
  const retry = attempt?.key === configKey ? attempt : null;
  const canLaunch = Boolean(retry || (freshRoute && (!native || (bridge?.available && bridge.state === "ready"))));
  const editorHome = freshRoute?.home ?? (native ? home ?? undefined : scenario && centerOf(scenario.bounds));
  const editorWaypoints = freshRoute?.waypoints ?? validWaypoints;
  const editorRoute = editorHome && editorWaypoints.length ? [editorHome, ...editorWaypoints, editorHome] : editorWaypoints;
  const runHome = run?.simulator === "python" ? centerOf(run.scenario.bounds) : undefined;
  const runWaypoints = run?.plan.waypoints ?? [];
  const runRoute = runHome && runWaypoints.length ? [runHome, ...runWaypoints, runHome] : runWaypoints;
  const acknowledged = live.data?.commands ?? [];
  const commands = submitted?.command.run_id === runId && !acknowledged.some((item) => item.command.id === submitted.command.id)
    ? [...acknowledged, submitted] : acknowledged;
  const waiting = (action: string) => commands.some((item) => item.command.action === action && ["pending", "accepted"].includes(item.state));
  const canTarget = run?.status === "running" || run?.status === "investigating";
  const targetOutside = !!(target && run && !inMissionBounds(target, run.scenario.bounds));
  const lastInvestigation = commands.filter((item) => item.command.action === "investigate").at(-1);

  useEffect(() => {
    if (!scenario || !canPreview) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const route = await write<Route>("/route", { scenario, plan, simulator }, "POST", controller.signal);
        if (!controller.signal.aborted) setPreview({ key: previewKey, route });
      } catch (err) {
        if (!controller.signal.aborted) setPreview({ key: previewKey, error: err instanceof Error ? err.message : String(err) });
      }
    }, 200);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [scenario, plan, simulator, canPreview, previewKey]);

  const perform = async (action: () => Promise<void>) => {
    setBusy(true); setError("");
    try { await action(); } catch (err) { setError(err instanceof Error ? err.message : String(err)); }
    finally { setBusy(false); }
  };
  const patch = <K extends keyof Plan>(key: K, value: Plan[K]) => setPlan((current) => ({ ...current, [key]: value }));
  const changeSimulator = (next: Simulator) => {
    setSimulator(next);
    setError("");
    if (next === "unreal") setPlan((current) => ({ ...current, strategy: "fixed", detector: "threshold", risk_model: "baseline" }));
  };
  const start = (event: FormEvent) => {
    event.preventDefault();
    if (!scenario || busy || !canLaunch) return;
    const next = retry ?? (freshRoute && { key: configKey, id: id("run"), plan: { ...plan, waypoints: freshRoute.waypoints } });
    if (!next) return;
    void perform(async () => {
      setAttempt(next);
      const created = await write<Run>("/runs", { id: next.id, scenario_id: scenario.id, scenario_revision: scenario.revision,
        simulator, plan: next.plan });
      setAttempt(null); setTarget(undefined); setRunId(created.id); reloadRuns();
    });
  };
  const send = (action: string) => {
    if (!run || (action === "investigate" && (!canTarget || !target || targetOutside))) return;
    void perform(async () => {
      const key = JSON.stringify([run.id, action, action === "investigate" ? target : null]);
      const next = commandAttempt?.key === key ? commandAttempt : { key, id: id("cmd") };
      setCommandAttempt(next);
      setSubmitted(await issue(run, action, action === "investigate" ? target : undefined, undefined, next.id));
      setCommandAttempt(null); live.reload();
    });
  };
  const addWaypoint = (point: Point) => {
    if (!scenario || !inMissionBounds(point, scenario.bounds)) {
      setWaypointError("Choose a point inside the blue mission boundary.");
      return;
    }
    if (plan.waypoints.length >= MAX_WAYPOINTS) {
      setWaypointError(`This route has reached its ${MAX_WAYPOINTS}-waypoint limit.`);
      return;
    }
    setWaypointError("");
    patch("waypoints", [...plan.waypoints, point]);
  };
  const editWaypoint = (index: number, axis: "lat" | "lon", value: number | null) => {
    setWaypointError("");
    patch("waypoints", plan.waypoints.map((point, i) => i === index ? { ...point, [axis]: value ?? NaN } : point));
  };

  return <div className="mission-stack">
    <Status error={error} />
    <div className="mission-columns">
      <form className="mission-panel mission-stack" onSubmit={start}>
        <h2>Mission plan</h2>
        <label>Simulator<select value={simulator} onChange={(e) => changeSimulator(e.target.value as Simulator)}>
          <option value="python">Python numerical simulation</option><option value="unreal">Unreal Engine · L_AeroValley</option>
        </select></label>
        {native && <div className="bridge-status" role="status">
          <strong>{capabilities.error ? "Bridge status unavailable" : capabilities.loading ? "Checking Unreal bridge…"
            : bridge?.state === "ready" ? "Unreal bridge ready" : bridge?.state === "busy" ? "Unreal bridge in use" : "Unreal bridge disconnected"}</strong>
          {capabilities.error ? <p>{capabilities.error}</p> : <p>{bridge?.reason}</p>}
          {home && <p>Dock {home.lat.toFixed(6)}°, {home.lon.toFixed(6)}°{bridge?.max_speed_mps != null && ` · speed limit ${bridge.max_speed_mps} m/s`}</p>}
        </div>}
        <label>Saved scenario<select value={scenarioId} onChange={(event) => { setWaypointError(""); setScenarioId(event.target.value); }}>
          <option value="">Choose a scenario</option>{scenarios.map((item) =>
            <option key={item.id} value={item.id}>{item.name} · rev {item.revision}</option>)}</select></label>
        <label>Objective<input maxLength={1000} value={plan.objective} onChange={(e) => patch("objective", e.target.value)} /></label>
        <div className="mission-fields">
          <label>Patrol strategy<select disabled={native} value={plan.strategy} onChange={(e) => patch("strategy", e.target.value as Plan["strategy"])}>
            <option value="fixed">Fixed coverage</option><option value="adaptive">Adaptive heuristic</option></select></label>
          <FormNumber name="Speed (m/s)" min={1} max={native ? bridge?.max_speed_mps ?? 30 : 30} step="any" value={plan.speed_mps}
            error={native && bridge?.max_speed_mps != null && plan.speed_mps > bridge.max_speed_mps ? `Choose a speed up to ${bridge.max_speed_mps} m/s for this pawn.` : undefined}
            onChange={(v) => patch("speed_mps", v ?? 0)} />
          <FormNumber name={native ? "Cruise altitude (m above home)" : "Altitude (m AGL)"} min={5} max={120} step="any" value={plan.altitude_agl_m} onChange={(v) => patch("altitude_agl_m", v ?? 0)} />
          <FormNumber name="Initial battery (%)" min={1} max={100} step="any" value={plan.initial_battery_pct} onChange={(v) => patch("initial_battery_pct", v ?? 0)} />
          <FormNumber name="Return reserve (%)" min={0} max={90} step="any" value={plan.reserve_pct} onChange={(v) => patch("reserve_pct", v ?? 0)} />
          <FormNumber name="Investigation dwell (s)" min={1} max={120} value={plan.investigation_dwell_s} onChange={(v) => patch("investigation_dwell_s", v ?? 0)} />
          <ModelFields plan={plan} set={setPlan} native={native} />
          <label className="mission-check"><input type="checkbox" checked={plan.automatic_investigation}
            onChange={(e) => patch("automatic_investigation", e.target.checked)} />Automatically investigate new incidents</label>
        </div>
        {plan.strategy === "adaptive" && <details><summary>Adaptive planner weights</summary><div className="mission-fields">
          {Object.entries({ revisit: 1, risk: 2, change: 1, uncertainty: 1, verification: 2, travel: 1, energy: 1, commitment_s: 20 })
            .map(([key, value]) => <FormNumber key={key} name={key === "commitment_s" ? "Minimum commitment (s)" : label(key)}
              min={key === "commitment_s" ? 1 : 0} max={key === "commitment_s" ? 300 : 10} step={key === "commitment_s" ? 1 : "any"}
              value={plan.adaptive?.[key] ?? value} onChange={(v) => patch("adaptive", { ...plan.adaptive, [key]: v ?? value })} />)}
        </div></details>}
        <div className="mission-actions">
          <button type="button" disabled={!canPreview || !currentPreview || busy} onClick={() => setPreviewRevision((current) => current + 1)}>Refresh route preview</button>
          <button className="primary" type="submit" disabled={!scenario || busy || !canLaunch}>{native ? "Start Unreal mission" : "Start mission"}</button>
        </div>
        {homeOutside && <p className="field-error">The Unreal dock is outside this scenario. Use the L_AeroValley starter or center the scenario on the connected dock in Scenario Studio.</p>}
        <Status error={currentPreview?.error} />
        {canPreview && !currentPreview && <p role="status">Updating route preview…</p>}
        {freshRoute && <p role="status">{freshRoute.waypoints.length} {freshRoute.waypoints.length === 1 ? "waypoint" : "waypoints"} · {freshRoute.distance_m.toFixed(0)} m loop · {freshRoute.duration_s.toFixed(0)} simulated s ·
          {" "}{freshRoute.battery_pct.toFixed(2)}% battery before {plan.reserve_pct}% reserve.</p>}
      </form>
      <section className="mission-panel mission-stack">
        <h2>Route editor</h2>
        {scenario ? <>
          <MissionMap scenario={scenario} home={editorHome} planned={editorRoute}
            waypoints={plan.waypoints.length ? editorWaypoints : undefined} onPick={addWaypoint} />
          <div className="mission-actions">
            <button disabled={plan.waypoints.length >= MAX_WAYPOINTS} onClick={() => addWaypoint(centerOf(scenario.bounds))}>Add coordinate waypoint</button>
            <button disabled={!freshRoute || plan.waypoints.length > 0} onClick={() => freshRoute && patch("waypoints", freshRoute.waypoints)}>Use generated waypoints</button>
            <button disabled={!plan.waypoints.length} onClick={() => { setWaypointError(""); patch("waypoints", []); }}>Reset to coverage route</button>
          </div>
          <p className="muted">Click inside the blue boundary to add waypoints in flight order. With no waypoints, the planner generates a coverage route.</p>
          <Status error={waypointError || (invalidWaypoints ? "Enter a latitude and longitude inside the blue boundary for every waypoint." : undefined)} />
          {plan.waypoints.length > 0 && <details open={plan.waypoints.length < 10}><summary>Edit {plan.waypoints.length} {plan.waypoints.length === 1 ? "waypoint" : "waypoints"}</summary>
            <div className="waypoint-list">{plan.waypoints.map((point, index) => <div className="mission-actions" key={index}>
              <FormNumber name={`Waypoint ${index + 1} latitude`} value={Number.isNaN(point.lat) ? null : point.lat}
                min={scenario.bounds.south} max={scenario.bounds.north} step="any" onChange={(v) => editWaypoint(index, "lat", v)} />
              <FormNumber name={`Waypoint ${index + 1} longitude`} value={Number.isNaN(point.lon) ? null : point.lon}
                min={scenario.bounds.west} max={scenario.bounds.east} step="any" onChange={(v) => editWaypoint(index, "lon", v)} />
              <button aria-label={`Remove waypoint ${index + 1}`}
                onClick={() => { setWaypointError(""); patch("waypoints", plan.waypoints.filter((_, i) => i !== index)); }}>Remove</button>
            </div>)}</div>
          </details>}
        </> : <p className="muted">Choose a saved scenario to edit waypoints.</p>}
      </section>
    </div>
    <section className="mission-panel mission-stack">
      <h2>Mission control and telemetry</h2>
      <RunSelect runs={runs} value={runId} onChange={(next) => { setRunId(next); setTarget(undefined); }} />
      <Status loading={live.loading} error={live.error} empty={runId ? undefined : "Start or select a recorded run."} />
      {run && <>
        <div className="mission-actions">
          <strong className="source-tag">{live.data?.source || simulatorName(run.simulator)} · {run.status}</strong>
          <span role="status">{terminal(run.status) ? "Recorded flight" : live.error ? "Connection unknown · telemetry stale"
            : live.data?.connected ? live.data.stale ? "Connected · telemetry stale" : "Simulator connected"
            : run.status === "queued" ? "Waiting for simulator acknowledgement" : "Simulator disconnected"}</span>
          <span>{run.sim_s} simulated s</span>
          <span>{run.detector.version} · {run.risk_model.version}</span>
          <a className="report-link" href={replayLink(run.id)}>Open recorded flight</a>
        </div>
        {run.failure && <p className="field-error">{run.failure}</p>}
        {!!live.data?.limitations?.length && <details open><summary>Simulator limitations</summary>
          <ul>{live.data.limitations.map((item) => <li key={item}>{item}</li>)}</ul></details>}
        <div className="mission-columns">
          <div className="mission-stack">
            <h3>Submitted mission route</h3>
            <MissionMap scenario={run.scenario} home={runHome} planned={runRoute} waypoints={runWaypoints}
              position={telemetry?.position} target={target} onPick={telemetry && canTarget ? setTarget : undefined} />
          </div>
          {!telemetry && <p className="muted">No flight telemetry has been recorded for this run.</p>}
          {telemetry && <div className="mission-stack">
            <p>{telemetry.battery_pct.toFixed(2)}% battery · {telemetry.distance_m.toFixed(1)} m flown · {flightAltitude(telemetry, run.simulator)}</p>
            <p>{telemetry.zone} · captured {utc(telemetry.capture_at)} (simulation clock)</p>
            <p>{telemetry.risk_status}</p>
            {Object.entries(telemetry.forecast).map(([kind, score]) => <p key={kind}>{label(kind)} forecast score {(score * 100).toFixed(1)}%</p>)}
            {canTarget && <>
              <p className="muted">Pick a point inside the blue mission boundary, or enter its coordinates.</p>
              <div className="mission-fields">
                <FormNumber name="Investigation latitude" value={target?.lat ?? null} min={-90} max={90} step="any"
                  onChange={(v) => setTarget(v === null ? undefined : { lat: v, lon: target?.lon ?? telemetry.position.lon, alt_m: 0 })} />
                <FormNumber name="Investigation longitude" value={target?.lon ?? null} min={-180} max={180} step="any"
                  onChange={(v) => setTarget(v === null ? undefined : { lat: target?.lat ?? telemetry.position.lat, lon: v, alt_m: 0 })} />
              </div>
              {targetOutside && <p className="field-error" role="alert">This target is outside the mission boundary. Choose a point inside the blue area.</p>}
            </>}
          </div>}
        </div>
        {!terminal(run.status) && <div className="mission-actions">
          <button onClick={() => send("investigate")} disabled={busy || !target || targetOutside || !canTarget || waiting("investigate")}>
            {run.status === "investigating" ? "Change investigation target" : "Request investigation"}
          </button>
          <button onClick={() => send("resume")} disabled={busy || run.status !== "investigating" || waiting("resume")}>Resume patrol</button>
          <button onClick={() => send("return")} disabled={busy || run.status === "returning" || waiting("return")}>Return to dock</button>
          <button onClick={() => send("stop")} disabled={busy || waiting("stop")}>Stop after return</button>
        </div>}
        {lastInvestigation && ["rejected", "expired", "failed"].includes(lastInvestigation.state) &&
          <p className="field-error" role="status">{lastInvestigation.reason}</p>}
        {telemetry && <><h3>Sensor health</h3><HealthTable health={telemetry.health} /></>}
        {!!commands.length && <><h3>Command acknowledgements</h3><CommandList commands={commands} /></>}
        {!!live.data?.recent_events.length && <details><summary>Recent mission and planning events</summary><ul>
          {live.data.recent_events.map((event) => <li key={event.id}>{event.sim_s} s · {label(event.kind)}
            <pre>{JSON.stringify(event.data, null, 2)}</pre></li>)}
        </ul></details>}
      </>}
    </section>
  </div>;
}
