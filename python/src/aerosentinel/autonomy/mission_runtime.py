"""Single-controller, fixed-step execution of a recorded numerical mission."""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from time import perf_counter

from aerosentinel_schemas import AlertStatus, GeoPoint, Observation, SensorType, utcnow
from aerosentinel_schemas.experiments import (
    CommandAcknowledgement,
    ExperimentRun,
    IncidentEvidence,
    MissionCommand,
    MissionEvent,
    MissionPlan,
    RecordedObservation,
    RunStatus,
    ScenarioDefinition,
    contains,
)
from aerosentinel_schemas.geo import haversine_m

from aerosentinel.geosim.scenario import CHANNELS, ScenarioWorld
from aerosentinel.intelligence.alerts import AlertEngine
from aerosentinel.intelligence.mission_models import MissionModels
from aerosentinel.intelligence.sensor_health import SensorMonitor
from aerosentinel.perception.measurement import measure
from aerosentinel.storage.experiments import ExperimentJournal
from aerosentinel.storage.repository import InMemoryRepository

from .adaptive import ZoneSignals, route_score
from .clock import SimClock
from .mock_drone import MockDrone
from .planner import plan_patrol

TERMINAL = frozenset({RunStatus.CANCELLED, RunStatus.COMPLETED, RunStatus.FAILED})
SIMULATION_EPOCH = datetime(2026, 6, 1, 6, tzinfo=timezone.utc)
DRAIN_PCT_PER_KM = 4.0


def dock_for(scenario: ScenarioDefinition) -> GeoPoint:
    bounds = scenario.bounds
    return GeoPoint(lat=(bounds.south + bounds.north) / 2, lon=(bounds.west + bounds.east) / 2)


def mission_route(scenario: ScenarioDefinition, plan: MissionPlan, home: GeoPoint | None = None) -> dict:
    home = home or dock_for(scenario)
    if any(not contains(scenario.bounds, point) for point in plan.waypoints):
        raise ValueError("All waypoints must be inside the scenario bounds")
    area = scenario.bounds
    south_west = GeoPoint(lat=area.south, lon=area.west)
    height = haversine_m(south_west, GeoPoint(lat=area.north, lon=area.west))
    width = haversine_m(south_west, GeoPoint(lat=area.south, lon=area.east))
    waypoints = plan.waypoints or plan_patrol(
        scenario.region_id, area, home, altitude_m=plan.altitude_agl_m, speed_mps=plan.speed_mps,
        swath_m=max(60, height / 12), sample_spacing_m=max(100, width / 20),
    ).waypoints
    # Geodesic-to-grid roundoff at the last sweep must survive preview -> save -> launch validation.
    waypoints = [GeoPoint(lat=max(area.south, min(area.north, point.lat)),
                          lon=max(area.west, min(area.east, point.lon)), alt_m=plan.altitude_agl_m)
                 for point in waypoints]
    path = [home, *waypoints, home]
    distance = sum(haversine_m(start, end) for start, end in zip(path, path[1:]))
    return {"home": home, "waypoints": waypoints, "distance_m": distance, "duration_s": distance / plan.speed_mps,
            "battery_pct": distance * DRAIN_PCT_PER_KM / 1000, "reserve_pct": plan.reserve_pct}


class MissionRuntime:
    def __init__(self, run: ExperimentRun, models: MissionModels, journal: ExperimentJournal) -> None:
        self.initialize_records(run, models, journal)
        self.world = ScenarioWorld(run.scenario, run.simulation_epoch)
        self.dock = dock_for(run.scenario)
        if not self.route:
            self.route = mission_route(run.scenario, run.plan)["waypoints"]
        self.drone = MockDrone(self.world, self.clock, self.dock, battery_pct=self.plan.initial_battery_pct,
                               drain_pct_per_km=DRAIN_PCT_PER_KM)
        self.monitors = {sensor: SensorMonitor(sensor, config)
                         for sensor, config in run.scenario.sensors.items() if sensor in CHANNELS}

    def initialize_records(self, run: ExperimentRun, models: MissionModels, journal: ExperimentJournal) -> None:
        self.run, self.models, self.journal = run, models, journal
        self.plan = run.plan
        self.clock = SimClock(run.simulation_epoch)
        self.route = run.plan.waypoints
        self.index = 0
        self.destination: GeoPoint | None = None
        self.commit_until = 0.0
        self.investigation: MissionCommand | None = None
        self.dwell_since: float | None = None
        self.dwell_captures = 0
        self.cancelling = False
        self.distance = 0.0
        self.visited: set[str] = set()
        self.signals: defaultdict[str, ZoneSignals] = defaultdict(ZoneSignals)
        self.samples: defaultdict[tuple[str, SensorType], deque[tuple[float, Observation]]] = defaultdict(
            lambda: deque(maxlen=2)
        )
        self.alert_repo = InMemoryRepository()
        self.alerts = AlertEngine(self.alert_repo)
        self.incidents: dict[str, IncidentEvidence] = {}
        self.auto_attempts: set[str] = set()
        self.risk_status = "Awaiting fresh measurements"
        self.probability: dict[str, float] = {}
        self.risk_time: float | None = None
        self.risk_zone: str | None = None

    def event(self, kind: str, **data) -> None:
        self.journal.event(MissionEvent(run_id=self.run.id, sim_s=self.run.sim_s, kind=kind, data=data))

    def status(self, status: RunStatus, reason: str) -> None:
        if self.run.status == status:
            return
        update = {"status": status}
        if status is RunStatus.RUNNING and self.run.started_at is None:
            update["started_at"] = utcnow()
        if status in TERMINAL:
            update["ended_at"] = utcnow()
        if status is RunStatus.FAILED:
            update["failure"] = reason
        self.run = self.run.model_copy(update=update)
        self.event("lifecycle", status=status.value, reason=reason)

    def command_state(self, item: CommandAcknowledgement, state: str, reason: str) -> None:
        updated = item.model_copy(update={"state": state, "reason": reason, "updated_at": utcnow()})
        self.journal.command(updated)
        self.event("command", **updated.model_dump(mode="json"))

    def enqueue(self, command: MissionCommand) -> CommandAcknowledgement:
        now = utcnow()
        item = CommandAcknowledgement(command=command, issued_at=now, updated_at=now,
                                      expires_at=now + timedelta(seconds=command.ttl_s), state="pending")
        self.journal.command(item)
        self.event("command", **item.model_dump(mode="json"))
        return item

    def _end_investigation(self, outcome: str) -> None:
        if self.investigation is not None:
            verification = "no_usable_captures" if self.dwell_captures == 0 else "not_confirmed"
            if outcome == "completed" and self.investigation.incident_id in self.incidents:
                key = self.investigation.incident_id
                evidence = self.incidents[key]
                alert = self.alert_repo.open_alert_by_key(evidence.alert.dedupe_key)
                if alert is not None and alert.verified:
                    self.signals[alert.zone_id].unverified = False
                    verification = "verified"
            self.event("investigation", command_id=self.investigation.id,
                       incident_id=self.investigation.incident_id, outcome=outcome,
                       usable_captures=self.dwell_captures, verification=verification)
        self.investigation = self.dwell_since = None
        self.dwell_captures = 0

    def _return(self, reason: str) -> None:
        self._end_investigation("interrupted")
        self.destination = self.dock
        self.status(RunStatus.RETURNING, reason)

    def _queue_safety_return(self, reason: str) -> None:
        safety = self.enqueue(MissionCommand(run_id=self.run.id, drone_id=self.plan.drone_id, action="return"))
        self.command_state(safety, "accepted", reason)
        self._return(reason)
        self.command_state(safety, "applied", reason)

    def _apply(self, item: CommandAcknowledgement) -> None:
        cmd = item.command
        if utcnow() >= item.expires_at:
            self.command_state(item, "expired", "Command lease elapsed before execution")
            return
        if cmd.drone_id != self.plan.drone_id:
            self.command_state(item, "rejected", "Command does not address the run's drone")
            return
        if self.run.status in TERMINAL or (self.run.status == RunStatus.QUEUED and cmd.action != "start"):
            self.command_state(item, "rejected", "Run cannot execute this command in its current state")
            return
        if cmd.action == "start" and self.run.status != RunStatus.QUEUED:
            self.command_state(item, "rejected", "Run has already started")
            return
        if cmd.action == "investigate":
            target = cmd.target
            if (self.run.status not in {RunStatus.RUNNING, RunStatus.INVESTIGATING} or target is None or
                    not contains(self.run.scenario.bounds, target)):
                self.command_state(item, "rejected", "Investigation requires an active patrol and a target in bounds")
                return
            state = self.drone.get_state()
            distance = haversine_m(state.position, target) + haversine_m(target, self.dock)
            needed = self.plan.reserve_pct + distance * DRAIN_PCT_PER_KM / 1000
            if needed > state.battery_pct:
                reason = f"Investigation and return need {needed:.2f}% including reserve. Battery is {state.battery_pct:.2f}%"
                self.command_state(item, "rejected", reason)
                self.event("investigation", command_id=cmd.id, incident_id=cmd.incident_id, outcome="rejected", reason=reason)
                self._queue_safety_return(reason)
                return
            time_needed = haversine_m(state.position, target) / self.plan.speed_mps + self.plan.investigation_dwell_s
            if self.run.sim_s + time_needed >= self.run.scenario.duration_s:
                self.command_state(item, "rejected", "Investigation cannot finish before the patrol time limit")
                self.event("investigation", command_id=cmd.id, incident_id=cmd.incident_id,
                           outcome="rejected", reason="Insufficient patrol time")
                return
        if cmd.action == "resume" and self.run.status != RunStatus.INVESTIGATING:
            self.command_state(item, "rejected", "Only an interrupted patrol can resume")
            return
        self.command_state(item, "accepted", "Numerical simulator owns this drone")
        if cmd.action == "start":
            self.status(RunStatus.RUNNING, "Patrol started")
            self.event("planned_route", points=[point.model_dump(mode="json") for point in self.route])
        elif cmd.action == "investigate":
            self._end_investigation("interrupted")
            self.destination = None
            self.investigation = cmd
            self.status(RunStatus.INVESTIGATING, "Bounded investigation started")
            self.event("investigation", command_id=cmd.id, incident_id=cmd.incident_id, outcome="started")
        elif cmd.action == "resume":
            self._end_investigation("interrupted")
            self.status(RunStatus.RUNNING, "Patrol resumed")
        else:
            self.cancelling |= cmd.action == "stop"
            self._return("Stop requested. Returning before cancellation" if self.cancelling else "Return requested")
        self.command_state(item, "applied", "Numerical controller applied command")

    def _target(self) -> GeoPoint:
        if self.run.status == RunStatus.RETURNING:
            return self.dock
        if self.investigation is not None and self.investigation.target is not None:
            return self.investigation.target.model_copy(update={"alt_m": self.plan.altitude_agl_m})
        state = self.drone.get_state()
        position = state.position
        if self.plan.strategy == "adaptive":
            if self.destination is not None and (
                self.run.sim_s < self.commit_until or haversine_m(position, self.destination) > 0.5
            ):
                return self.destination
            scored = []
            for point in self.route:
                zone = self.world.zone_of(point)
                if haversine_m(position, point) <= 0.5:
                    continue
                factors = route_score(self.plan.adaptive, self.signals[zone], self.run.sim_s, position,
                                      point, self.dock, state.battery_pct, self.plan.reserve_pct, DRAIN_PCT_PER_KM)
                if factors is not None:
                    scored.append((sum(factors.values()), point, zone, factors))
            if scored:
                score, self.destination, zone, factors = max(scored, key=lambda row: row[0])
                self.commit_until = self.run.sim_s + self.plan.adaptive.commitment_s
                self.event("route_decision", zone=zone, target=self.destination.model_dump(mode="json"),
                           score=score, contributions=factors, commitment_until_s=self.commit_until)
                return self.destination
            self._queue_safety_return("No adaptive destination preserves the return reserve")
            return self.dock
        target = self.route[self.index]
        energy = (haversine_m(position, target) + haversine_m(target, self.dock)) * DRAIN_PCT_PER_KM / 1000
        if energy + self.plan.reserve_pct > state.battery_pct:
            self._queue_safety_return("Next patrol leg and return would violate the battery reserve")
            return self.dock
        return target

    def capture(self) -> None:
        seconds = int(self.run.sim_s)
        state = self.drone.get_state()
        zone = self.world.zone_of(state.position)
        self.visited.add(zone)
        signals = self.signals[zone]
        signals.last_visit_s = seconds
        due = [sensor for sensor, monitor in self.monitors.items() if seconds % monitor.config.interval_s == 0]
        batch = self.drone.capture(due, region_id=self.run.scenario.region_id, zone_id=zone, patrol_id=self.run.id)
        valid = []
        for obs in batch:
            monitor = self.monitors[obs.sensor]
            usable = monitor.record(seconds, obs)
            if obs.readings or obs.image_uri:
                self.journal.observation(RecordedObservation(
                    run_id=self.run.id, observation=obs, arrived_at=utcnow(),
                    capture_sim_s=seconds, available_sim_s=seconds,
                ))
            if usable:
                valid.append(obs)
                self.samples[(zone, obs.sensor)].append((seconds, obs))
        health = [monitor.snapshot(seconds) for monitor in self.monitors.values()]
        if self.dwell_since is not None:
            self.dwell_captures += len(valid)
        if health:
            signals.uncertainty = sum(item.status != "good" for item in health) / len(health)
        for obs in valid:
            self._detect(obs, health)
        self._forecast(zone, valid)
        self.event("telemetry", position=state.position.model_dump(mode="json"), mode=state.mode.value,
                   battery_pct=state.battery_pct, distance_m=self.distance, zone=zone,
                   capture_at=state.timestamp.isoformat(), coverage_zones=sorted(self.visited),
                   health=[item.model_dump(mode="json") for item in health], risk_status=self.risk_status,
                   forecast=self.probability if self.risk_zone == zone else {}, forecast_sim_s=self.risk_time,
                   forecast_zone=self.risk_zone)

    def _detect(self, obs, health) -> None:
        started = perf_counter()
        try:
            detections = self.models.detector.detect(obs)
        except Exception as exc:
            self.event("inference", task="detection", status="failed", model=self.run.detector.version,
                       latency_ms=(perf_counter() - started) * 1000, reason=str(exc), observation_id=obs.id)
            return
        self.event("inference", task="detection", status="ok", model=self.run.detector.version,
                   latency_ms=(perf_counter() - started) * 1000, observation_id=obs.id)
        for detection in detections:
            measurement = measure(detection, obs)
            verified = bool(
                self.investigation and self.dwell_since is not None
                and self.investigation.incident_id in self.incidents
                and self.incidents[self.investigation.incident_id].alert.hazard == detection.hazard
                and self.incidents[self.investigation.incident_id].alert.zone_id == obs.zone_id
            )
            alert = self.alerts.on_detection(detection, obs.region_id, obs.zone_id, verified=verified,
                                             measurement=measurement)
            previous = self.incidents.get(alert.id)
            explanation = f"{detection.model_version} detected {detection.hazard.value} (confidence {detection.confidence:.2f})"
            if detection.hazard.value == "flood" and measurement and self.plan.detector == "threshold":
                explanation = (f"Measured water depth {measurement.value:.2f} m met the configured "
                               f"{self.models.detector.thr:g} m threshold")
            evidence = IncidentEvidence(
                run_id=self.run.id, alert=alert, location=previous.location if previous else detection.geo or obs.position,
                first_observed_at=previous.first_observed_at if previous else obs.timestamp,
                last_observed_at=obs.timestamp, detection=detection, measurement=measurement, observation_id=obs.id,
                image_uri=obs.image_uri, health=health, risk_model_version=self.run.risk_model.version,
                explanation=explanation,
            )
            self.incidents[alert.id] = evidence
            self.signals[obs.zone_id].unverified = any(
                incident.alert.zone_id == obs.zone_id and not incident.alert.verified
                for incident in self.incidents.values()
            )
            self.event("incident", **evidence.model_dump(mode="json"))
            if (self.plan.automatic_investigation and self.run.status == RunStatus.RUNNING
                    and alert.id not in self.auto_attempts):
                self.auto_attempts.add(alert.id)
                self.enqueue(MissionCommand(run_id=self.run.id, drone_id=self.plan.drone_id, action="investigate",
                                            target=evidence.location, incident_id=alert.id))

    def _forecast(self, zone: str, valid: list[Observation]) -> None:
        started = perf_counter()
        scores = {}
        reason = "Waiting for a causal temporal window"
        config = self.run.scenario.sensors
        if self.models.temporal is None:
            inputs = (SensorType.WATER_LEVEL, SensorType.SOIL_MOISTURE, SensorType.RAINFALL)
            samples = [self.samples[(zone, sensor)] for sensor in inputs]
            if any(not rows or self.monitors[sensor].snapshot(self.run.sim_s).status in {"stale", "unavailable"}
                   or self.run.sim_s - rows[-1][0] >= config[sensor].interval_s * config[sensor].stale_intervals
                   for sensor, rows in zip(inputs, samples)):
                reason = "Baseline unavailable. Water, soil and rain each require a fresh valid sample in this zone"
            elif len(samples[0]) < 2 or samples[0][-1][0] - samples[0][-2][0] > 2 * config[inputs[0]].interval_s:
                reason = "Baseline unavailable. A second recent water sample is required to calculate change"
            elif valid:
                (before, earlier), (after, later) = samples[0]
                change = later.readings["water_depth_m"] - earlier.readings["water_depth_m"]
                self.signals[zone].change = min(1, abs(change))
                risk = self.models.risk.predict(
                    self.run.scenario.region_id, zone, self.clock.now(),
                    soil_moisture=samples[1][-1][1].readings["soil_moisture_fraction"],
                    rain_mm_h=samples[2][-1][1].readings["rainfall_mm_per_hour"],
                    level_slope_m_per_day=change / (after - before) * 86400,
                )
                scores = {risk.hazard.value: risk.score}
                reason = "Baseline forecast from fresh same-zone readings"
                self.event("risk_drivers", zone=zone, drivers=risk.drivers,
                           observation_ids=[earlier.id, later.id, samples[1][-1][1].id, samples[2][-1][1].id])
            elif self.risk_zone == zone and self.probability:
                return
        elif valid:
            try:
                scores = self.models.temporal.predict(zone, self.run.sim_s, valid) or {}
                if scores:
                    reason = "Temporal forecast from a masked numerical-domain window"
            except Exception as exc:
                reason = f"Temporal inference failed: {exc}"
                self.event("inference", task="forecast", model=self.run.risk_model.version, status="failed",
                           latency_ms=(perf_counter() - started) * 1000, reason=reason)
        if scores:
            self.signals[zone].risk, self.signals[zone].risk_at_s = max(scores.values()), self.run.sim_s
            self.event("inference", task="forecast", status="ok", model=self.run.risk_model.version,
                       latency_ms=(perf_counter() - started) * 1000, zone=zone, scores=scores,
                       horizon_s=self.run.risk_model.horizon_s, threshold=0.7)
        elif self.models.temporal is not None and not valid and self.risk_zone == zone and self.risk_time is not None:
            if self.run.sim_s - self.risk_time <= self.models.temporal.freshness:
                return
        self.risk_status, self.probability, self.risk_zone = reason, scores, zone
        self.risk_time = self.run.sim_s if scores else None

    def acknowledge(self, incident_id: str) -> IncidentEvidence | None:
        evidence = self.incidents.get(incident_id)
        if evidence is None or evidence.alert.status == AlertStatus.ACKNOWLEDGED:
            return evidence
        alert = evidence.alert.model_copy(update={"status": AlertStatus.ACKNOWLEDGED, "updated_at": utcnow()})
        self.alert_repo.upsert_alert(alert)
        updated = evidence.model_copy(update={"alert": alert})
        self.incidents[incident_id] = updated
        self.event("incident_acknowledged", **updated.model_dump(mode="json"))
        return updated

    def step(self) -> None:
        # One writer owns this transition, including observations and every outcome it produces.
        for item in self.journal.commands(self.run.id):
            if item.state == "pending":
                self._apply(item)
        if self.run.status == RunStatus.QUEUED:
            self.status(RunStatus.FAILED, "Start command did not apply")
        if self.run.status in TERMINAL:
            self.journal.put("run", self.run)
            return
        if self.run.sim_s == 0:
            self.capture()
        if self.run.sim_s >= self.run.scenario.duration_s and self.run.status != RunStatus.RETURNING:
            self._return("Configured patrol duration elapsed")
        target = self._target()
        previous = self.drone.get_state().position
        arrived = self.drone.move_for(target, self.plan.speed_mps, 1)
        self.distance += haversine_m(previous, self.drone.get_state().position)
        self.clock.advance(timedelta(seconds=1))
        self.run = self.run.model_copy(update={"sim_s": self.run.sim_s + 1})
        if arrived and self.run.status == RunStatus.INVESTIGATING and self.dwell_since is None:
            self.dwell_since = self.run.sim_s
        self.capture()
        if arrived and self.run.status == RunStatus.RETURNING:
            self.status(RunStatus.CANCELLED if self.cancelling else RunStatus.COMPLETED, "Docked and stopped")
        elif (self.dwell_since is not None and self.run.sim_s - self.dwell_since >= self.plan.investigation_dwell_s):
            self._end_investigation("completed")
            self.status(RunStatus.RUNNING, "Investigation dwell complete. Patrol resumed")
        elif arrived and self.run.status == RunStatus.RUNNING and self.plan.strategy == "fixed":
            self.index = (self.index + 1) % len(self.route)
        self.journal.put("run", self.run)
