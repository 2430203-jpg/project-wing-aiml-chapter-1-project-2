import { useState, type FormEvent } from "react";
import { ApiError, downloadJson, id, label, type Capabilities, type Hazard, type Point, type Scenario, type Sensor, type Weather, useResource, write } from "./api";
import { FormNumber, MissionMap, Status } from "./common";

const emptySensor: Sensor = {
  interval_s: 5, noise_sd: 0, bias: 0, dropout: 0, outage_start_s: null, outage_end_s: null,
  stale_intervals: 2, jump_limit: null, stuck_samples: 6,
};
const sensorUnits: Record<string, string> = {
  water_level: "m", rainfall: "mm/h", soil_moisture: "fraction", weather: "°C", thermal: "°C", rgb: "m²",
};

function centerOnDock(draft: Scenario, dock: Point): Scenario {
  const bounds = draft.bounds;
  const lat = dock.lat - (bounds.south + bounds.north) / 2;
  const lon = dock.lon - (bounds.west + bounds.east) / 2;
  return {
    ...draft,
    bounds: { south: bounds.south + lat, west: bounds.west + lon, north: bounds.north + lat, east: bounds.east + lon },
    hazards: draft.hazards.map((hazard) => ({ ...hazard, location: {
      ...hazard.location, lat: hazard.location.lat + lat, lon: hazard.location.lon + lon,
    } })),
  };
}

export function ScenarioStudio({ saved, starters, onSave, onLaunch }: {
  saved: Scenario[]; starters: Scenario[]; onSave: () => void; onLaunch: (scenario: Scenario) => void;
}) {
  const [draft, setDraft] = useState<Scenario | null>(null);
  const [pickedHazard, setPickedHazard] = useState<number | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const bridge = useResource<Capabilities>(draft ? "/capabilities" : null, 5000);
  const dock = bridge.data?.unreal.state !== "disconnected" && !bridge.error ? bridge.data?.unreal.home : null;
  const set = <K extends keyof Scenario>(key: K, value: Scenario[K]) => setDraft((current) => current && ({ ...current, [key]: value }));
  const fields = error?.fields ?? {};
  const open = (scenario: Scenario) => { setError(null); setMessage(""); setPickedHazard(null); setDraft(scenario); };
  const clone = (scenario: Scenario, name = `${scenario.name} copy`) =>
    open({ ...scenario, id: id("scenario"), revision: 1, name });
  const updateHazard = (index: number, next: Partial<Hazard>) =>
    draft && set("hazards", draft.hazards.map((item, i) => i === index ? { ...item, ...next } : item));
  const addHazard = () => draft && set("hazards", [...draft.hazards, {
    kind: "flood", location: { lat: (draft.bounds.south + draft.bounds.north) / 2,
      lon: (draft.bounds.west + draft.bounds.east) / 2, alt_m: 0 },
    trigger_s: 60, development_s: 180, peak_s: 120, recession_s: 120, radius_m: 160, peak_depth_m: 1.2, peak_intensity: null,
  }]);
  const updateSensor = (key: string, settings: Sensor | null) => {
    if (!draft) return;
    const sensors = { ...draft.sensors };
    if (settings) sensors[key] = settings;
    else delete sensors[key];
    set("sensors", sensors);
  };

  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!draft) return;
    setBusy(true); setError(null); setMessage("");
    try {
      const exists = saved.some((item) => item.id === draft.id);
      const result = await write<Scenario>(exists ? `/scenarios/${draft.id}` : "/scenarios", draft, exists ? "PUT" : "POST");
      setDraft(result); setMessage(`Saved revision ${result.revision}.`); onSave();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(String(err)));
    } finally { setBusy(false); }
  };

  const importFile = async (file: File) => {
    try {
      if (file.size > 1_000_000) throw new Error("Scenario files must be under 1 MB");
      const config: unknown = JSON.parse(await file.text());
      const checked = await write<Scenario>("/scenarios/validate", config);
      clone(checked, checked.name);
      setMessage("Imported as an editable draft.");
    } catch (err) { setError(err instanceof ApiError ? err : new ApiError(String(err))); }
  };

  const persisted = saved.find((scenario) => scenario.id === draft?.id);
  const savedDraft = persisted && JSON.stringify(persisted) === JSON.stringify(draft);
  return <div className="mission-stack">
    <div className="mission-panel">
      <div className="mission-actions">
        <label>Saved scenarios<select value={persisted?.id ?? ""} onChange={(event) => {
          const selected = saved.find((item) => item.id === event.target.value);
          if (selected) open(selected);
        }}><option value="">Choose saved scenario</option>{saved.map((item) =>
          <option key={item.id} value={item.id}>{item.name} · rev {item.revision}</option>)}</select></label>
        <label>Starter scenarios<select value="" onChange={(event) => {
          const selected = starters.find((item) => item.id === event.target.value);
          if (selected) clone(selected, selected.name);
        }}><option value="">Load a starter into a draft</option>{starters.map((item) =>
          <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <button disabled={!starters[0]} onClick={() => {
          const template = starters[0];
          if (template) clone({ ...template, hazards: [], hazard_zones: [], description: "" }, "New scenario");
        }}>New scenario</button>
        <label>Import JSON<input type="file" accept="application/json,.json" onChange={(event) => {
          const file = event.target.files?.[0]; if (file) void importFile(file); event.target.value = "";
        }} /></label>
      </div>
      <Status error={error?.message} empty={draft ? undefined : "Create a scenario, load a starter, or import a saved JSON definition."} />
      {message && <p role="status">{message}</p>}
    </div>
    {draft && <form onSubmit={save} className="mission-stack">
      <div className="mission-columns">
        <section className="mission-panel mission-stack">
          <h2>Scenario and region</h2>
          <div className="mission-fields">
            <label>Name<input required maxLength={120} value={draft.name} onChange={(e) => set("name", e.target.value)} />
              {fields.name && <small className="field-error">{fields.name}</small>}</label>
            <label>Region ID<input required pattern="[A-Za-z0-9_\-]{1,80}" value={draft.region_id}
              onChange={(e) => set("region_id", e.target.value)} />{fields.region_id && <small className="field-error">{fields.region_id}</small>}</label>
            <FormNumber name="Seed" value={draft.seed} min={0} max={2147483647} error={fields.seed} onChange={(v) => set("seed", v ?? 0)} />
            <FormNumber name="Patrol duration (s)" value={draft.duration_s} min={10} max={3600} error={fields.duration_s} onChange={(v) => set("duration_s", v ?? 0)} />
            <label>Simulation speed<select value={draft.speed_multiplier} onChange={(e) => set("speed_multiplier", Number(e.target.value))}>
              {[1, 2, 5, 10, 20, 50].map((speed) => <option key={speed} value={speed}>{speed}×</option>)}</select></label>
            <label className="mission-check"><input type="checkbox" checked={draft.evaluation_only} onChange={(e) => set("evaluation_only", e.target.checked)} />
              Held-out evaluation scenario</label>
          </div>
          <label>Description<textarea maxLength={3000} value={draft.description} onChange={(e) => set("description", e.target.value)} /></label>
          {dock && <div><button type="button" onClick={() => {
            setDraft(centerOnDock(draft, dock));
            setMessage("Moved the draft bounds and hazard locations to the connected Unreal dock. Save the scenario to use these coordinates.");
          }}>Center scenario on Unreal dock</button></div>}
          <div className="mission-fields">
            {(["south", "west", "north", "east"] as const).map((side) => <FormNumber key={side} name={`${side} (°)`}
              value={draft.bounds[side]} min={side === "south" || side === "north" ? -85 : -180}
              max={side === "south" || side === "north" ? 85 : 180} step="any" error={fields[`bounds.${side}`]}
              onChange={(value) => set("bounds", { ...draft.bounds, [side]: value ?? 0 })} />)}
            <FormNumber name="Zone rows" value={draft.zone_rows} min={1} max={5} error={fields.zone_rows} onChange={(v) => set("zone_rows", v ?? 1)} />
            <FormNumber name="Zone columns" value={draft.zone_cols} min={1} max={5} error={fields.zone_cols} onChange={(v) => set("zone_cols", v ?? 1)} />
          </div>
          <fieldset><legend>Eligible hazard zones (empty allows all)</legend><div className="mission-actions">
            {Array.from({ length: Math.min(25, draft.zone_rows * draft.zone_cols) }, (_, index) => {
              const key = `z-${Math.floor(index / draft.zone_cols)}${index % draft.zone_cols}`;
              return <label className="mission-check" key={key}><input type="checkbox" checked={draft.hazard_zones.includes(key)}
                onChange={(e) => set("hazard_zones", e.target.checked ? [...draft.hazard_zones, key] : draft.hazard_zones.filter((item) => item !== key))} />{key}</label>;
            })}
          </div></fieldset>
        </section>
        <section className="mission-panel mission-stack">
          <h2>Zone and hazard preview</h2>
          <MissionMap scenario={draft} showHazards onPick={pickedHazard === null ? undefined : (location) => {
            updateHazard(pickedHazard, { location }); setPickedHazard(null);
          }} />
          <p className="muted">{pickedHazard === null ? "Hazard centres and selected zones are shown on the map." : "Click the map to place the selected hazard."}</p>
        </section>
      </div>
      <section className="mission-panel mission-stack">
        <h2>Hazards</h2>
        {!draft.hazards.length && <p className="muted">No hazards configured. A sensor-only scenario can still run.</p>}
        {draft.hazards.map((hazard, index) => <fieldset key={index}>
          <legend>Hazard {index + 1}</legend>
          <div className="mission-fields">
            <label>Type<select value={hazard.kind} onChange={(e) => updateHazard(index, e.target.value === "fire"
              ? { kind: "fire", peak_depth_m: null, peak_intensity: .9 } : { kind: "flood", peak_depth_m: 1.2, peak_intensity: null })}>
              <option value="flood">Flood</option><option value="fire">Fire</option></select></label>
            {(["lat", "lon"] as const).map((axis) => <FormNumber key={axis} name={axis === "lat" ? "Latitude (°)" : "Longitude (°)"}
              value={hazard.location[axis]} min={axis === "lat" ? -90 : -180} max={axis === "lat" ? 90 : 180} step="any"
              error={fields[`hazards.${index}.location.${axis}`]} onChange={(v) => updateHazard(index, { location: { ...hazard.location, [axis]: v ?? 0 } })} />)}
            {([["trigger_s", "Trigger delay (s)"], ["development_s", "Development (s)"], ["peak_s", "Peak hold (s)"],
              ["recession_s", "Recession (s)"], ["radius_m", "Maximum radius (m)"]] as const).map(([key, title]) =>
              <FormNumber key={key} name={title} value={hazard[key]} min={key === "radius_m" ? 1 : 0}
                max={key === "radius_m" ? 5000 : 3600} error={fields[`hazards.${index}.${key}`]} onChange={(v) => updateHazard(index, { [key]: v ?? 0 })} />)}
            {hazard.kind === "flood"
              ? <FormNumber name="Peak water depth (m)" value={hazard.peak_depth_m} min={.01} max={20} step="any" error={fields[`hazards.${index}.peak_depth_m`]} onChange={(v) => updateHazard(index, { peak_depth_m: v })} />
              : <FormNumber name="Peak fire intensity (0–1)" value={hazard.peak_intensity} min={.01} max={1} step="any" error={fields[`hazards.${index}.peak_intensity`]} onChange={(v) => updateHazard(index, { peak_intensity: v })} />}
          </div>
          {fields[`hazards.${index}`] && <small className="field-error">{fields[`hazards.${index}`]}</small>}
          <div className="mission-actions"><button type="button" onClick={() => setPickedHazard(index)}>Place on map</button>
            <button type="button" onClick={() => { set("hazards", draft.hazards.filter((_, i) => i !== index)); setPickedHazard(null); }}>Remove hazard</button></div>
        </fieldset>)}
        <div><button type="button" onClick={addHazard} disabled={draft.hazards.length >= 12}>Add hazard</button></div>
      </section>
      <section className="mission-panel mission-stack">
        <h2>Weather</h2><div className="mission-fields">
          <label>Preset<select value={draft.weather.preset} onChange={(e) => set("weather", { ...draft.weather, preset: e.target.value as Weather["preset"] })}>
            {["clear", "storm", "dry_wind"].map((preset) => <option key={preset} value={preset}>{label(preset)}</option>)}</select></label>
          {([["rainfall_mm_h", "Rain (mm/h)", 0, 300], ["wind_speed_mps", "Initial wind (m/s)", 0, 70],
            ["end_wind_speed_mps", "Final wind (m/s)", 0, 70], ["air_temperature_c", "Temperature (°C)", -60, 60]] as const).map(([key, title, min, max]) =>
            <FormNumber key={key} name={title} value={draft.weather[key]} min={min} max={max} step="any" error={fields[`weather.${key}`]}
              onChange={(v) => set("weather", { ...draft.weather, [key]: v })} />)}
        </div>
      </section>
      <section className="mission-panel mission-stack">
        <h2>Sensors</h2><p className="muted">RGB and thermal produce scalar proxies in the numerical simulator. Weather faults affect temperature.</p>
        {[...new Set([...Object.keys(sensorUnits), ...Object.keys(draft.sensors)])].map((key) => {
          const sensor = draft.sensors[key];
          return <fieldset key={key}><legend>{label(key)}</legend>
            <label className="mission-check"><input type="checkbox" checked={!!sensor}
              onChange={(e) => updateSensor(key, e.target.checked ? emptySensor : null)} />Enabled</label>
            {sensor && <div className="mission-fields">
              {([
                ["interval_s", "Capture interval (s)", 1, 300, 1], ["noise_sd", `Noise SD (${sensorUnits[key] ?? "native unit"})`, 0, 200, "any"],
                ["bias", `Bias (${sensorUnits[key] ?? "native unit"})`, -200, 200, "any"], ["dropout", "Dropout probability (0–1)", 0, 1, "any"],
                ["outage_start_s", "Outage start (s)", 0, 3600, 1], ["outage_end_s", "Outage end (s)", 0, 3600, 1],
                ["stale_intervals", "Stale after (capture intervals)", 1, 10, "any"], ["jump_limit", "Jump limit (primary channel)", .001, 10000, "any"],
                ["stuck_samples", "Samples before stuck warning", 3, 100, 1],
              ] as const).map(([field, title, min, max, step]) =>
                <FormNumber key={field} name={title} value={sensor[field]} min={min} max={max} step={step}
                  error={fields[`sensors.${key}.${field}`]} onChange={(v) => updateSensor(key,
                    { ...sensor, [field]: v ?? (field === "interval_s" || field === "stale_intervals" || field === "stuck_samples" ? min :
                      field === "noise_sd" || field === "bias" || field === "dropout" ? 0 : null) })} />)}
            </div>}
            {fields[`sensors.${key}`] && <small className="field-error">{fields[`sensors.${key}`]}</small>}
          </fieldset>;
        })}
      </section>
      <div className="mission-panel mission-actions">
        <button className="primary" disabled={busy} type="submit">{busy ? "Saving…" : "Save scenario"}</button>
        <button type="button" onClick={() => clone(draft)}>Duplicate</button>
        <button type="button" onClick={() => downloadJson(`${draft.id}.json`, draft)}>Export JSON</button>
        <button type="button" disabled={!savedDraft} onClick={() => onLaunch(draft)}>Configure mission</button>
        <Status error={error?.message} />
      </div>
    </form>}
  </div>;
}
