"""Evaluation-only truth matching and portable experiment exports."""
from __future__ import annotations

import html
import json
from statistics import mean, pstdev

from aerosentinel_schemas import GeoPoint
from aerosentinel_schemas.experiments import ExperimentRun
from aerosentinel_schemas.geo import haversine_m

from aerosentinel.geosim.scenario import ScenarioWorld
from aerosentinel.storage.experiments import ExperimentJournal

MATCHING = (
    "Detection uses one-to-one greedy matching. First alert in each run/zone/hazard is eligible. "
    "Match an unused event of the same hazard while active, within its configured maximum radius. "
    "Forecasts must cross 0.70 in the event centre's zone strictly before onset and within the recorded horizon. "
    "A score already above threshold on the first prediction is a crossing. An event occurs if its onset falls "
    "within the configured patrol horizon, even if the drone returned early or the run failed. Missed events "
    "remain in recall. Delay and lead are conditional on matched events. Coverage uses all scenario grid zones. "
    "False alerts use actually simulated mission hours. Sensor availability is captures passing range and jump "
    "checks divided by scheduled captures. Counts and unavailable denominators accompany per-seed results."
)


def metrics(run: ExperimentRun, journal: ExperimentJournal) -> dict:
    events = journal.events(run.id, run.sim_s)
    telemetry = [event for event in events if event.kind == "telemetry"]
    latest = telemetry[-1].data if telemetry else {}
    truth = [hazard for hazard in run.scenario.hazards if hazard.trigger_s < run.scenario.duration_s]
    matched: set[int] = set()
    delays = []
    leads: dict[int, float] = {}
    alert_ids: set[str] = set()
    previous_forecasts: dict[tuple[str, str], float] = {}
    world = ScenarioWorld(run.scenario, run.simulation_epoch)
    for event in events:
        data = event.data
        if event.kind == "incident":
            alert_id = data["alert"]["id"]
            if alert_id in alert_ids:
                continue
            alert_ids.add(alert_id)
            location = GeoPoint.model_validate(data["location"])
            eligible = [
                (haversine_m(location, hazard.location), index)
                for index, hazard in enumerate(truth) if index not in matched and hazard.kind == data["alert"]["hazard"]
                and hazard.trigger_s <= event.sim_s <= hazard.trigger_s + hazard.development_s
                + hazard.peak_s + hazard.recession_s
                and haversine_m(location, hazard.location) <= hazard.radius_m
            ]
            if eligible:
                _, index = min(eligible)
                matched.add(index)
                delays.append(event.sim_s - truth[index].trigger_s)
        if event.kind == "inference" and data.get("task") == "forecast" and data.get("status") == "ok":
            for kind, score in data["scores"].items():
                key = data["zone"], kind
                crossing = previous_forecasts.get(key, 0) < data["threshold"] <= score
                previous_forecasts[key] = score
                if not crossing:
                    continue
                candidates = [
                    (hazard.trigger_s - event.sim_s, index) for index, hazard in enumerate(truth)
                    if index not in leads and hazard.kind == kind and world.zone_of(hazard.location) == data["zone"]
                    and 0 < hazard.trigger_s - event.sim_s <= data["horizon_s"]
                ]
                if candidates:
                    lead, index = min(candidates)
                    leads[index] = lead
    false_alerts = len(alert_ids) - len(matched)
    health = latest.get("health", [])
    due = sum(sensor["expected"] for sensor in health)
    usable = sum(sensor["received"] - sensor["invalid"] for sensor in health)
    investigations = [event for event in events if event.kind == "investigation"]
    requests = [event for event in events if event.kind == "command" and event.data["state"] == "pending"
                and event.data["command"]["action"] == "investigate"]
    completed = sum(event.data.get("outcome") == "completed" for event in investigations)
    latencies = [event.data["latency_ms"] for event in events if event.kind == "inference"
                 and event.data.get("status") == "ok"]
    visited = len(latest.get("coverage_zones", []))
    result = {
        "run_id": run.id, "scenario": run.scenario.name, "scenario_id": run.scenario.id,
        "scenario_revision": run.scenario.revision, "seed": run.scenario.seed,
        "strategy": run.plan.strategy, "detector": run.detector.version,
        "risk_model": run.risk_model.version, "status": run.status.value, "failure": run.failure,
        "truth_events": len(truth), "matched_events": len(matched), "missed_events": len(truth) - len(matched),
        "alerts": len(alert_ids), "false_alerts": false_alerts, "forecast_matches": len(leads),
        "precision": len(matched) / len(alert_ids) if alert_ids else None,
        "recall": len(matched) / len(truth) if truth else None,
        "false_alerts_per_sim_hour": false_alerts * 3600 / run.sim_s if run.sim_s else None,
        "detection_delay_s": mean(delays) if delays else None,
        "forecast_lead_s": mean(leads.values()) if leads else None,
        "coverage": visited / (run.scenario.zone_rows * run.scenario.zone_cols),
        "zones_visited": visited, "distance_m": latest.get("distance_m"),
        "energy_pct": max(0, (telemetry[0].data["battery_pct"] if run.simulator == "unreal" else
                              run.plan.initial_battery_pct) - latest["battery_pct"]) if latest else None,
        "investigations_requested": len(requests), "investigations_completed": completed,
        "investigation_completion": completed / len(requests) if requests else None,
        "scheduled_captures": due, "usable_captures": usable,
        "sensor_availability": usable / due if due else None,
        "inference_count": len(latencies), "inference_latency_ms": mean(latencies) if latencies else None,
        "inference_failures": sum(event.kind == "inference" and event.data.get("status") == "failed" for event in events),
        "simulated_s": run.sim_s,
    }
    return result


def variation(results: list[dict]) -> list[dict]:
    numeric = ("precision", "recall", "false_alerts_per_sim_hour", "detection_delay_s", "forecast_lead_s",
               "coverage", "distance_m", "energy_pct", "investigation_completion", "sensor_availability",
               "inference_latency_ms", "missed_events")
    groups: dict[tuple, list[dict]] = {}
    for row in results:
        key = row["plan_index"], row["strategy"], row["detector"], row["risk_model"]
        groups.setdefault(key, []).append(row)
    output = []
    for key, rows in groups.items():
        aggregate = {}
        for name in numeric:
            values = [row[name] for row in rows if row[name] is not None]
            aggregate[name] = {"n": len(values), "mean": mean(values) if values else None,
                               "sd": pstdev(values) if values else None}
        totals = {name: sum(row[name] for row in rows) for name in (
            "truth_events", "matched_events", "missed_events", "alerts", "false_alerts", "forecast_matches",
        )}
        totals["pooled_recall"] = totals["matched_events"] / totals["truth_events"] if totals["truth_events"] else None
        totals["pooled_precision"] = totals["matched_events"] / totals["alerts"] if totals["alerts"] else None
        output.append({"plan_index": key[0], "strategy": key[1], "detector": key[2], "risk_model": key[3],
                       "runs": len(rows), "failed_runs": sum(row["status"] == "failed" for row in rows),
                       "totals": totals, "metrics": aggregate})
    return output


def report(run: ExperimentRun, journal: ExperimentJournal) -> dict:
    events = journal.events(run.id, run.sim_s)
    observations = journal.observations(run.id, run.sim_s)
    telemetry = [event.data for event in events if event.kind == "telemetry"]
    route = next((event.data["points"] for event in events if event.kind == "planned_route"), [])
    if run.simulator == "unreal":
        limitations = [
            "Distance joins acknowledged geographic poses and changes in height above home. "
            "Energy is the battery percentage change between the first and last recorded poses.",
            "Evaluation matches the configured scenario hazards. The native ground-truth recorder has a separate timeline.",
        ]
        configurations = [event.data for event in events if event.kind == "native_configuration"]
        if configurations:
            limitations.extend(configurations[-1].get("unsupported_parameters", []))
        for sensor in ("rgb", "thermal"):
            if sensor in run.scenario.sensors:
                count = sum(row.observation.sensor == sensor and bool(row.observation.image_uri) for row in observations)
                name = "RGB" if sensor == "rgb" else "False-colour thermal"
                limitations.append(f"{name} frames available in the recorded flight: {count}.")
    else:
        limitations = [
            "Numerical rendering is unavailable. Python RGB and thermal are scalar proxies.",
            "Distance and energy use horizontal kinematics and a linear battery model.",
        ]
    if run.risk_model.identifier == "baseline":
        limitations.append("Baseline 24-hour flood risk is uncalibrated for this compressed synthetic world. "
                           "Timing comparisons are illustrative.")
    limitations.append("Model inference latency includes per-call overhead and varies with machine load.")
    return {
        "label": "Synthetic simulation experiment", "run": run.model_dump(mode="json"),
        "metrics": metrics(run, journal), "matching": MATCHING, "planned_route": route,
        "executed_route": [item["position"] for item in telemetry], "sensor_health": telemetry[-1]["health"] if telemetry else [],
        "timeline": [event.model_dump(mode="json") for event in events if event.kind != "telemetry"],
        "observations": [item.model_dump(mode="json") for item in observations],
        "limitations": limitations,
    }


def report_html(data: dict) -> str:
    run = data["run"]
    esc = lambda value: html.escape(str(value))  # noqa: E731
    route = data["executed_route"]
    planned = data["planned_route"]
    area = run["scenario"]["bounds"]

    def points(path: list[dict]) -> str:
        return " ".join(f"{15 + 570 * (point['lon'] - area['west']) / (area['east'] - area['west']):.1f},"
                        f"{285 - 270 * (point['lat'] - area['south']) / (area['north'] - area['south']):.1f}"
                        for point in path)

    timeline = "".join(f"<li>{item['sim_s']:g} s — {esc(item['kind'])} — {esc(item['data'].get('explanation', item['data'].get('reason', '')))}"
                       f" <small>{esc(item['data'].get('observation_id', ''))}</small></li>"
                       for item in data["timeline"] if item["kind"] in {
                           "incident", "incident_acknowledged", "lifecycle", "investigation", "command", "route_decision"})
    sections = "".join(f"<h2>{title}</h2><pre>{esc(json.dumps(data[key], indent=2))}</pre>" for title, key in (
        ("Run configuration and model identity", "run"), ("Metrics", "metrics"),
        ("Sensor health", "sensor_health"), ("Limitations", "limitations")))
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{esc(run['scenario']['name'])} · AeroSentinel</title>
<style>body{{max-width:900px;margin:2rem auto;padding:0 1rem;font:16px system-ui;color:#18232e}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#eef3f9;padding:1rem}}svg{{max-width:100%;background:#eef3f9}}</style>
<h1>{esc(run['scenario']['name'])}</h1><p>{esc(data['label'])} · {esc(run['id'])} · {esc(run['status'])}</p>
<p>{esc(run['plan']['objective'])}</p><h2>Mission route</h2>
<p>Gray dashed line shows the planned route. Blue shows the executed route.</p>
<svg viewBox="0 0 600 300" role="img" aria-label="Planned and executed geographic route">
<polyline points="{points(planned)}" fill="none" stroke="#556478" stroke-dasharray="4 4"/>
<polyline points="{points(route)}" fill="none" stroke="#1768aa" stroke-width="2"/></svg>
<h2>Incident and mission timeline</h2><ul>{timeline or '<li>No events recorded</li>'}</ul>
<h2>Evaluation method</h2><p>{esc(data['matching'])}</p>{sections}</html>"""
