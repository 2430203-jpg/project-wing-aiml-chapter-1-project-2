"""Scenario, mission, replay and comparison API backed by the experiment journal."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import timedelta
from threading import Event
from time import monotonic
from typing import Annotated, Literal

from aerosentinel_schemas import AlertStatus, Contract, new_id, utcnow
from aerosentinel_schemas.experiments import (
    BenchmarkResult,
    CommandAcknowledgement,
    ExperimentRun,
    Identifier,
    IncidentEvidence,
    MissionCommand,
    MissionEvent,
    MissionPlan,
    RunStatus,
    ScenarioDefinition,
)
from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.responses import Response
from pydantic import Field

from aerosentinel.autonomy.experiment_evaluation import MATCHING, metrics, report, report_html, variation
from aerosentinel.autonomy.mission_runtime import SIMULATION_EPOCH, TERMINAL, MissionRuntime, mission_route
from aerosentinel.autonomy.unreal_bridge import UnrealAgentBridge
from aerosentinel.autonomy.unreal_mission import NativeWorld, UnrealMission, bridge_directory
from aerosentinel.geosim.scenario import CHANNELS
from aerosentinel.geosim.starters import STARTERS, WORLD_LEVEL, valley_starter
from aerosentinel.intelligence.mission_models import MissionModels
from aerosentinel.storage.experiments import ExperimentJournal
from aerosentinel.storage.image_store import ImageStore


class RunRequest(Contract):
    scenario_id: Identifier
    scenario_revision: int = Field(ge=1)
    plan: MissionPlan
    simulator: Literal["python", "unreal"] = "python"
    id: Identifier = Field(default_factory=lambda: new_id("run"))


class PreviewRequest(Contract):
    scenario: ScenarioDefinition
    plan: MissionPlan
    simulator: Literal["python", "unreal"] = "python"


class ScenarioReference(Contract):
    id: Identifier
    revision: int = Field(ge=1)


class BenchmarkRequest(Contract):
    scenario_id: Identifier
    scenario_revision: int = Field(ge=1)
    additional_scenarios: list[ScenarioReference] = Field(default_factory=list, max_length=4)
    seeds: list[Annotated[int, Field(ge=0, le=2_147_483_647)]] = Field(min_length=1, max_length=20)
    plans: list[MissionPlan] = Field(min_length=2, max_length=4)


class ExperimentService:
    def __init__(self, journal: ExperimentJournal, images: ImageStore | None = None) -> None:
        self.journal = journal
        self.images = images
        self.bridge_dir = bridge_directory()
        self.stopping = Event()
        self.pool: ThreadPoolExecutor | None = None
        self.active: dict[str, MissionRuntime] = {}

    @asynccontextmanager
    async def lifespan(self, app: FastAPI):
        with self.journal.own_runtime():
            self.stopping.clear()
            self.recover()
            with ThreadPoolExecutor(max_workers=5, thread_name_prefix="mission") as pool:
                self.pool = pool
                try:
                    yield
                finally:
                    self.stopping.set()
                    self.pool = None

    def recover(self) -> None:
        with self.journal.transaction():
            for run in self.journal.list("run", ExperimentRun):
                if run.status not in TERMINAL:
                    self.fail(run, "API restarted before the previous simulator session finished")
            for bench in self.journal.list("benchmark", BenchmarkResult):
                if bench.status in {"queued", "running"}:
                    cases_per_plan = len(bench.seeds) * (1 + len(bench.additional_scenarios))
                    rows = list(bench.results)
                    completed_ids = {row["run_id"] for row in rows}
                    for index, run_id in enumerate(bench.run_ids):
                        run = self.journal.get("run", run_id, ExperimentRun)
                        if run is not None and run_id not in completed_ids:
                            rows.append({"plan_index": index // cases_per_plan, **metrics(run, self.journal)})
                    self.journal.put("benchmark", bench.model_copy(update={
                        "status": "failed", "failure": "API restarted during comparison", "finished_at": utcnow(),
                        "results": rows,
                    }))

    def fail(self, run: ExperimentRun, reason: str) -> ExperimentRun:
        now = utcnow()
        failed = run.model_copy(update={"status": RunStatus.FAILED, "failure": reason, "ended_at": now})
        self.journal.put("run", failed)
        self.journal.event(MissionEvent(run_id=run.id, sim_s=run.sim_s, kind="lifecycle",
                                        data={"status": "failed", "reason": reason}))
        for item in self.journal.commands(run.id):
            if item.state in {"pending", "accepted"}:
                expired = item.expires_at <= now
                invalidated = item.model_copy(update={"state": "expired" if expired else "failed",
                                                      "reason": reason, "updated_at": now})
                self.journal.command(invalidated)
                self.journal.event(MissionEvent(run_id=run.id, sim_s=run.sim_s, kind="command",
                                                data=invalidated.model_dump(mode="json")))
        return failed

    def prepare(
        self, scenario: ScenarioDefinition, plan: MissionPlan, run_id: str, models: MissionModels,
    ) -> MissionRuntime:
        unsupported = set(scenario.sensors) - CHANNELS.keys()
        if unsupported:
            raise ValueError(f"Python simulator does not provide these configurable sensors: {', '.join(sorted(unsupported))}")
        route = mission_route(scenario, plan)
        configured = plan.model_copy(update={"waypoints": route["waypoints"]})
        return MissionRuntime(ExperimentRun(
            id=run_id, scenario=scenario, plan=configured, simulator_version="geosim-mission/1",
            simulation_epoch=SIMULATION_EPOCH, detector=models.detector_identity, risk_model=models.risk_identity,
        ), models, self.journal)

    def persist_start(self, runtime: MissionRuntime) -> None:
        run = runtime.run
        self.journal.put("run", run)
        runtime.event("lifecycle", status="queued", reason=f"Waiting for the {run.simulator} simulator")
        runtime.enqueue(MissionCommand(id=f"start-{run.id}" if len(run.id) < 74 else new_id("cmd"),
                                       run_id=run.id, drone_id=run.plan.drone_id, action="start"))
        self.active[run.id] = runtime

    def execute(self, runtime: MissionRuntime, *, paced: bool) -> ExperimentRun:
        next_step = monotonic()
        try:
            while runtime.run.status not in TERMINAL and not self.stopping.is_set():
                before = runtime.run.sim_s
                if isinstance(runtime, UnrealMission):
                    runtime.step()
                else:
                    with self.journal.transaction():
                        runtime.step()
                if paced:
                    next_step += (runtime.run.sim_s - before) / runtime.run.scenario.speed_multiplier
                    # Slow execution remains logically correct and never leaps over a capture.
                    self.stopping.wait(max(0, next_step - monotonic()))
            if runtime.run.status in TERMINAL:
                return runtime.run
            reason = "API shut down during the mission"
        except Exception as exc:
            reason = f"Simulator failed ({type(exc).__name__}): {exc}"
        finally:
            if runtime.run.status in TERMINAL:
                with self.journal.lock:
                    self.active.pop(runtime.run.id, None)
        with self.journal.transaction():
            saved = self.journal.get("run", runtime.run.id, ExperimentRun) or runtime.run
            self.active.pop(runtime.run.id, None)
            return self.fail(saved, reason)

    def compare(self, bench: BenchmarkResult, models: list[MissionModels]) -> None:
        bench = bench.model_copy(update={"status": "running"})
        with self.journal.transaction():
            self.journal.put("benchmark", bench)
        try:
            for index, plan in enumerate(bench.plans):
                cases = [(definition, seed) for definition in [bench.scenario, *bench.additional_scenarios]
                         for seed in bench.seeds]
                for definition, seed in cases:
                    if self.stopping.is_set():
                        raise RuntimeError("API shut down during the comparison")
                    scenario = definition.model_copy(update={"seed": seed})
                    runtime = self.prepare(scenario, plan, new_id("run"), models[index].for_run())
                    with self.journal.transaction():
                        self.persist_start(runtime)
                        bench = bench.model_copy(update={"run_ids": [*bench.run_ids, runtime.run.id]})
                        self.journal.put("benchmark", bench)
                    run = self.execute(runtime, paced=False)
                    row = {"plan_index": index, **metrics(run, self.journal)}
                    bench = bench.model_copy(update={"results": [*bench.results, row]})
                    with self.journal.transaction():
                        self.journal.put("benchmark", bench)
            bench = bench.model_copy(update={"status": "completed"})
        except Exception as exc:
            bench = bench.model_copy(update={"status": "failed", "failure": str(exc)})
        with self.journal.transaction():
            self.journal.put("benchmark", bench.model_copy(update={"finished_at": utcnow()}))


def install_experiments(app: FastAPI, service: ExperimentService) -> None:
    journal = service.journal
    router = APIRouter(prefix="/experiments", tags=["Experiments"])

    def get_run(run_id: str) -> ExperimentRun:
        run = journal.get("run", run_id, ExperimentRun)
        if run is None:
            raise HTTPException(404, "Run not found")
        return run

    def get_scenario(scenario_id: str, revision: int) -> ScenarioDefinition:
        scenario = journal.get("scenario", scenario_id, ScenarioDefinition)
        if scenario is None:
            raise HTTPException(404, "Saved scenario not found")
        if scenario.revision != revision:
            raise HTTPException(409, "Scenario has changed. Reload its current revision")
        return scenario

    @router.get("/capabilities")
    def capabilities() -> dict:
        try:
            world = NativeWorld.read(service.bridge_dir)
            with journal.lock:
                busy = world.busy or any(isinstance(runtime, UnrealMission) for runtime in service.active.values())
            native = {"available": service.pool is not None and not busy, "state": "busy" if busy else "ready",
                      "images": world.rendering,
                      "reason": "A controller owns the Unreal drone" if busy else f"{WORLD_LEVEL} mission bridge is ready",
                      **world.model_dump(include={"level", "home", "drone_id", "max_speed_mps", "max_range_m", "max_above_home_m"})}
        except ConnectionError as exc:
            native = {"available": False, "state": "disconnected", "reason": str(exc), "level": None, "home": None}
        return {
            "python": {"available": service.pool is not None, "sensors": list(CHANNELS), "images": False,
                       "unsupported": ["RGB/thermal image rendering", "gas sensors", "ellipsoidal altitude"]},
            "unreal": native,
        }

    @router.get("/starters")
    def starter_scenarios() -> list[ScenarioDefinition]:
        try:
            home = NativeWorld.read(service.bridge_dir).home
        except ConnectionError:
            home = None
        return [*STARTERS, valley_starter(home)]

    @router.get("/scenarios")
    def scenarios() -> list[ScenarioDefinition]:
        return journal.list("scenario", ScenarioDefinition)

    @router.post("/scenarios/validate")
    def validate_scenario(scenario: ScenarioDefinition) -> ScenarioDefinition:
        return scenario

    @router.post("/scenarios", status_code=201)
    def create_scenario(scenario: ScenarioDefinition) -> ScenarioDefinition:
        with journal.transaction():
            if journal.get("scenario", scenario.id, ScenarioDefinition):
                raise HTTPException(409, "Scenario ID already exists. Duplicate to save a new scenario")
            saved = scenario.model_copy(update={"revision": 1})
            journal.put("scenario", saved)
            return saved

    @router.put("/scenarios/{scenario_id}")
    def update_scenario(scenario_id: str, scenario: ScenarioDefinition) -> ScenarioDefinition:
        if scenario_id != scenario.id:
            raise HTTPException(422, "Scenario ID does not match the URL")
        with journal.transaction():
            get_scenario(scenario_id, scenario.revision)
            saved = scenario.model_copy(update={"revision": scenario.revision + 1})
            journal.put("scenario", saved)
            return saved

    @router.post("/route")
    def preview_route(request: PreviewRequest) -> dict:
        try:
            if request.simulator == "unreal":
                return NativeWorld.read(service.bridge_dir).route(request.scenario, request.plan)
            return mission_route(request.scenario, request.plan)
        except ConnectionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/runs")
    def runs() -> list[ExperimentRun]:
        return journal.list("run", ExperimentRun)

    @router.post("/runs", status_code=202)
    def launch(request: RunRequest) -> ExperimentRun:
        if service.pool is None:
            raise HTTPException(503, "Mission worker is offline")
        existing = journal.get("run", request.id, ExperimentRun)
        if existing:
            try:
                supplied_route = (mission_route(existing.scenario, request.plan)["waypoints"] if request.plan.waypoints
                                  or existing.simulator == "python" else existing.plan.waypoints)
            except ValueError as exc:
                raise HTTPException(409, "Run ID already belongs to a different configuration") from exc
            if (existing.simulator != request.simulator or existing.scenario.id != request.scenario_id
                    or existing.scenario.revision != request.scenario_revision
                    or existing.plan != request.plan.model_copy(update={"waypoints": supplied_route})):
                raise HTTPException(409, "Run ID already belongs to a different experiment configuration")
            return existing
        scenario = get_scenario(request.scenario_id, request.scenario_revision)
        try:
            if request.simulator == "unreal":
                world = NativeWorld.read(service.bridge_dir)
                if world.busy:
                    raise HTTPException(409, "The Unreal drone already has an active controller")
                if request.plan.detector != "threshold" or request.plan.risk_model != "baseline":
                    raise ValueError("Managed Unreal missions currently support the threshold detector and baseline risk model")
                route = world.route(scenario, request.plan)
                plan = request.plan.model_copy(update={"waypoints": route["waypoints"]})
                models = MissionModels(plan)
                run = ExperimentRun(id=request.id, scenario=scenario, plan=plan, simulator="unreal",
                                    simulator_version=f"UE {world.engine_version} · {WORLD_LEVEL} · {world.protocol}",
                                    simulation_epoch=SIMULATION_EPOCH, detector=models.detector_identity,
                                    risk_model=models.risk_identity)
                runtime = UnrealMission(run, models, journal, world, UnrealAgentBridge(service.bridge_dir), service.images)
            else:
                runtime = service.prepare(scenario, request.plan, request.id, MissionModels(request.plan))
        except ConnectionError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        with journal.transaction():
            existing = journal.get("run", request.id, ExperimentRun)
            if existing:
                if existing.simulator != request.simulator or existing.scenario != scenario or existing.plan != runtime.run.plan:
                    raise HTTPException(409, "Run ID already belongs to a different experiment configuration")
                return existing
            if len(service.active) >= 4:
                raise HTTPException(409, "All mission slots are active")
            if request.simulator == "unreal" and any(isinstance(r, UnrealMission) for r in service.active.values()):
                raise HTTPException(409, "A managed mission already owns the local Unreal bridge")
            service.persist_start(runtime)
        queued = runtime.run
        service.pool.submit(service.execute, runtime, paced=True)
        return queued

    @router.get("/runs/{run_id}")
    def run_detail(run_id: str) -> ExperimentRun:
        return get_run(run_id)

    @router.get("/runs/{run_id}/commands")
    def commands(run_id: str) -> list[CommandAcknowledgement]:
        get_run(run_id)
        return journal.commands(run_id)

    @router.post("/runs/{run_id}/commands", status_code=202)
    def issue(run_id: str, command: MissionCommand) -> CommandAcknowledgement:
        if command.run_id != run_id:
            raise HTTPException(422, "Command run ID does not match the URL")
        with journal.transaction():
            run = get_run(run_id)
            existing = next((item for item in journal.commands(run_id) if item.command.id == command.id), None)
            if existing:
                if existing.command != command:
                    raise HTTPException(409, "Command ID already belongs to a different request")
                return existing
            runtime = service.active.get(run_id)
            if command.incident_id and command.action == "investigate" and (
                runtime is None or command.incident_id not in runtime.incidents
                or command.target != runtime.incidents[command.incident_id].location
            ):
                raise HTTPException(422, "Investigation target must match the selected incident in this run")
            if runtime is not None and run.status not in TERMINAL:
                return runtime.enqueue(command)
            now = utcnow()
            item = CommandAcknowledgement(
                command=command, issued_at=now, expires_at=now + timedelta(seconds=command.ttl_s),
                updated_at=now, state="rejected", reason="Run has no active controller",
            )
            journal.command(item)
            journal.event(MissionEvent(run_id=run.id, sim_s=run.sim_s, kind="command", data=item.model_dump(mode="json")))
            return item

    @router.get("/runs/{run_id}/replay")
    def replay(run_id: str, through_s: float | None = Query(default=None, ge=0, le=20000)) -> dict:
        with journal.lock:
            run = get_run(run_id)
            through = min(through_s, run.sim_s) if through_s is not None else run.sim_s
            return {"run_id": run.id, "through_s": through, "duration_s": run.sim_s,
                    "events": journal.events(run.id, through), "observations": journal.observations(run.id, through)}

    @router.get("/runs/{run_id}/telemetry")
    def telemetry(run_id: str) -> dict:
        with journal.lock:
            run = get_run(run_id)
            telemetry_rows = journal.events(run_id, run.sim_s, kinds=("telemetry",), latest=1)
            recent = journal.events(run_id, run.sim_s, kinds=("lifecycle", "route_decision", "investigation", "native_configuration"), latest=20)
            latest = telemetry_rows[0] if telemetry_rows else None
            active = service.active.get(run_id)
            connected = active is not None and run.status not in TERMINAL
            source = "Python numerical simulation"
            limitations = []
            if run.simulator == "unreal":
                source = f"Unreal Engine · {WORLD_LEVEL}"
                connected = isinstance(active, UnrealMission) and active.connected and run.status not in TERMINAL
                if connected:
                    try:
                        connected = NativeWorld.read(service.bridge_dir).instance == active.native.instance
                    except ConnectionError:
                        connected = False
                configured = journal.events(run_id, run.sim_s, kinds=("native_configuration",), latest=1)
                limitations = configured[0].data["unsupported_parameters"] if configured else []
            return {"run": run, "source": source, "connected": connected, "limitations": limitations,
                    "stale": run.status not in TERMINAL and (latest is None or (utcnow() - latest.recorded_at).total_seconds() > 5),
                    "telemetry": latest, "commands": journal.commands(run_id),
                    "recent_events": recent}

    @router.get("/runs/{run_id}/incidents")
    def incidents(run_id: str) -> dict:
        with journal.lock:
            run = get_run(run_id)
            kinds = ("incident", "incident_acknowledged", "investigation", "command")
            return {"events": [item for item in journal.events(run.id, run.sim_s, kinds=kinds)
                               if item.kind != "command" or item.data["command"]["incident_id"]]}

    @router.post("/runs/{run_id}/incidents/{incident_id}/acknowledge")
    def acknowledge(run_id: str, incident_id: str) -> IncidentEvidence:
        with journal.transaction():
            run = get_run(run_id)
            runtime = service.active.get(run_id)
            if runtime is not None and run.status not in TERMINAL:
                evidence = runtime.acknowledge(incident_id)
            else:
                evidence = next((IncidentEvidence.model_validate(event.data)
                                 for event in reversed(journal.events(
                                     run.id, run.sim_s, kinds=("incident", "incident_acknowledged"),
                                 )) if event.data["alert"]["id"] == incident_id), None)
                if evidence and evidence.alert.status != AlertStatus.ACKNOWLEDGED:
                    evidence = evidence.model_copy(update={"alert": evidence.alert.model_copy(update={
                        "status": AlertStatus.ACKNOWLEDGED, "updated_at": utcnow(),
                    })})
                    journal.event(MissionEvent(run_id=run.id, sim_s=run.sim_s, kind="incident_acknowledged",
                                                data=evidence.model_dump(mode="json")))
            if evidence is None:
                raise HTTPException(404, "Incident not found in this run")
            return evidence

    @router.get("/benchmarks")
    def benchmarks() -> list[BenchmarkResult]:
        return journal.list("benchmark", BenchmarkResult)

    @router.get("/benchmarks/{bench_id}")
    def benchmark_results(bench_id: str) -> dict:
        bench = journal.get("benchmark", bench_id, BenchmarkResult)
        if bench is None:
            raise HTTPException(404, "Comparison not found")
        return {"benchmark": bench, "variation": variation(bench.results), "matching": MATCHING}

    @router.post("/benchmarks", status_code=202)
    def compare(request: BenchmarkRequest) -> BenchmarkResult:
        if service.pool is None:
            raise HTTPException(503, "Mission worker is offline")
        scenario = get_scenario(request.scenario_id, request.scenario_revision)
        additional = [get_scenario(item.id, item.revision) for item in request.additional_scenarios]
        definitions = [scenario, *additional]
        if (any(not item.evaluation_only for item in definitions) or len(set(request.seeds)) != len(request.seeds)
                or len({item.id for item in definitions}) != len(definitions)):
            raise HTTPException(422, "Use an evaluation-only scenario and distinct held-out seeds")
        if len(definitions) * len(request.plans) * len(request.seeds) > 80:
            raise HTTPException(422, "Compare up to 80 total runs per batch")
        try:
            models = [MissionModels(plan) for plan in request.plans]
            for plan, model in zip(request.plans, models):
                for definition in definitions:
                    service.prepare(definition, plan, new_id("run"), model)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        bench = BenchmarkResult(scenario=scenario, additional_scenarios=additional, seeds=request.seeds,
                                plans=request.plans)
        with journal.transaction():
            if any(item.status in {"queued", "running"} for item in journal.list("benchmark", BenchmarkResult)):
                raise HTTPException(409, "A comparison is already running")
            journal.put("benchmark", bench)
        service.pool.submit(service.compare, bench, models)
        return bench

    @router.get("/runs/{run_id}/report.{format}")
    def export(run_id: str, format: Literal["html", "json"]) -> Response:
        with journal.lock:
            data = report(get_run(run_id), journal)
        return Response(
            report_html(data) if format == "html" else json.dumps(data, indent=2),
            media_type="text/html" if format == "html" else "application/json",
            headers={"Content-Disposition": f'attachment; filename="{run_id}.{format}"'},
        )

    app.include_router(router)
