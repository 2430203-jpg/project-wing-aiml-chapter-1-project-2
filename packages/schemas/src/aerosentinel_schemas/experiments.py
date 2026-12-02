"""Versioned records for an AeroSentinel simulation experiment."""
from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, JsonValue, model_validator

from .common import BoundingBox, Contract, GeoPoint, SensorType, UtcDatetime, new_id, utcnow
from .models import Alert, Detection, Measurement, Observation

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")]
Seconds = Annotated[int, Field(ge=0, le=3600)]
Fraction = Annotated[float, Field(ge=0, le=1)]


def contains(bounds: BoundingBox, point: GeoPoint) -> bool:
    return bounds.south <= point.lat <= bounds.north and bounds.west <= point.lon <= bounds.east


class HazardDefinition(Contract):
    kind: Literal["flood", "fire"]
    location: GeoPoint
    trigger_s: Seconds = 60
    development_s: Seconds = 180
    peak_s: Seconds = 120
    recession_s: Seconds = 120
    radius_m: float = Field(default=160, gt=0, le=5000)
    peak_depth_m: float | None = Field(default=None, gt=0, le=20)
    peak_intensity: float | None = Field(default=None, gt=0, le=1)

    @model_validator(mode="after")
    def verify_parameters(self) -> HazardDefinition:
        if self.kind == "flood" and (self.peak_depth_m is None or self.peak_intensity is not None):
            raise ValueError("Flood requires peak_depth_m and accepts no peak_intensity")
        if self.kind == "fire" and (self.peak_intensity is None or self.peak_depth_m is not None):
            raise ValueError("Fire requires peak_intensity and accepts no peak_depth_m")
        if not (self.development_s or self.peak_s or self.recession_s):
            raise ValueError("At least one hazard phase must have a positive duration")
        return self


class WeatherDefinition(Contract):
    preset: Literal["clear", "storm", "dry_wind"] = "clear"
    rainfall_mm_h: float | None = Field(default=None, ge=0, le=300)
    wind_speed_mps: float | None = Field(default=None, ge=0, le=70)
    air_temperature_c: float | None = Field(default=None, ge=-60, le=60)
    end_wind_speed_mps: float | None = Field(default=None, ge=0, le=70)


class SensorConfiguration(Contract):
    interval_s: int = Field(default=5, ge=1, le=300)
    noise_sd: float = Field(default=0, ge=0, le=200)
    bias: float = Field(default=0, ge=-200, le=200)
    dropout: Fraction = 0
    outage_start_s: Seconds | None = None
    outage_end_s: Seconds | None = None
    stale_intervals: float = Field(default=2, ge=1, le=10)
    jump_limit: float | None = Field(default=None, gt=0, le=10000)
    stuck_samples: int = Field(default=6, ge=3, le=100)

    @model_validator(mode="after")
    def verify_outage(self) -> SensorConfiguration:
        if self.outage_start_s is None and self.outage_end_s is None:
            return self
        if self.outage_start_s is None or self.outage_end_s is None or self.outage_start_s >= self.outage_end_s:
            raise ValueError("Outage requires a start and a later end")
        return self


def default_sensors() -> dict[SensorType, SensorConfiguration]:
    return {
        SensorType.WATER_LEVEL: SensorConfiguration(noise_sd=0.03),
        SensorType.RAINFALL: SensorConfiguration(interval_s=10, noise_sd=0.15),
        SensorType.SOIL_MOISTURE: SensorConfiguration(interval_s=10, noise_sd=0.01),
        SensorType.WEATHER: SensorConfiguration(interval_s=10, noise_sd=0.1),
        SensorType.THERMAL: SensorConfiguration(noise_sd=1),
        SensorType.RGB: SensorConfiguration(interval_s=10),
    }


class ScenarioDefinition(Contract):
    schema_version: Literal["aero.scenario/1"] = "aero.scenario/1"
    id: Identifier = Field(default_factory=lambda: new_id("scenario"))
    revision: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=3000)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    region_id: Identifier = "river-valley"
    bounds: BoundingBox
    zone_rows: int = Field(default=3, ge=1, le=5)
    zone_cols: int = Field(default=3, ge=1, le=5)
    hazard_zones: list[str] = Field(default_factory=list, max_length=25)
    hazards: list[HazardDefinition] = Field(default_factory=list, max_length=12)
    weather: WeatherDefinition = Field(default_factory=WeatherDefinition)
    sensors: dict[SensorType, SensorConfiguration] = Field(default_factory=default_sensors)
    duration_s: int = Field(default=480, ge=10, le=3600)
    speed_multiplier: Literal[1, 2, 5, 10, 20, 50] = 20
    evaluation_only: bool = False

    @model_validator(mode="after")
    def verify_geography(self) -> ScenarioDefinition:
        area = self.bounds
        if not (-85 < area.south < area.north < 85 and area.west < area.east):
            raise ValueError("Bounds must be ordered, non-crossing and within ±85° latitude")
        if area.north - area.south > 0.1 or area.east - area.west > 0.1:
            raise ValueError("Bounds must span at most 0.1° per axis")
        zones = {f"z-{row}{col}" for row in range(self.zone_rows) for col in range(self.zone_cols)}
        if set(self.hazard_zones) - zones:
            raise ValueError("Selected zones must exist in the configured grid")
        for hazard in self.hazards:
            if not contains(area, hazard.location):
                raise ValueError("Hazard locations must be inside the scenario bounds")
            row = min(self.zone_rows - 1, int((hazard.location.lat - area.south) / (area.north - area.south) * self.zone_rows))
            col = min(self.zone_cols - 1, int((hazard.location.lon - area.west) / (area.east - area.west) * self.zone_cols))
            if self.hazard_zones and f"z-{row}{col}" not in self.hazard_zones:
                raise ValueError("Hazard locations must be inside a selected zone")
        return self


class AdaptiveWeights(Contract):
    revisit: float = Field(default=1, ge=0, le=10)
    risk: float = Field(default=2, ge=0, le=10)
    change: float = Field(default=1, ge=0, le=10)
    uncertainty: float = Field(default=1, ge=0, le=10)
    verification: float = Field(default=2, ge=0, le=10)
    travel: float = Field(default=1, ge=0, le=10)
    energy: float = Field(default=1, ge=0, le=10)
    commitment_s: int = Field(default=20, ge=1, le=300)


class MissionPlan(Contract):
    drone_id: Identifier = "DRN-001"
    objective: str = Field(default="Monitor the scenario area", max_length=1000)
    strategy: Literal["fixed", "adaptive"] = "fixed"
    waypoints: list[GeoPoint] = Field(default_factory=list, max_length=500)
    speed_mps: float = Field(default=10, ge=1, le=30)
    altitude_agl_m: float = Field(default=30, ge=5, le=120)
    reserve_pct: float = Field(default=20, ge=0, le=90)
    initial_battery_pct: float = Field(default=100, gt=0, le=100)
    investigation_dwell_s: int = Field(default=15, ge=1, le=120)
    automatic_investigation: bool = False
    adaptive: AdaptiveWeights = Field(default_factory=AdaptiveWeights)
    detector: Literal["threshold", "yolo"] = "threshold"
    risk_model: Literal["baseline", "lstm"] = "baseline"


class RunStatus(StrEnum):
    DRAFT = "draft"
    READY = "ready"
    QUEUED = "queued"
    RUNNING = "running"
    INVESTIGATING = "investigating"
    RETURNING = "returning"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class ModelIdentity(Contract):
    identifier: str
    version: str
    configuration: dict[str, JsonValue] = Field(default_factory=dict)
    required_inputs: list[str]
    supported_hazards: list[str]
    horizon_s: float | None = Field(default=None, gt=0)


class ExperimentRun(Contract):
    schema_version: Literal["aero.experiment/1"] = "aero.experiment/1"
    id: Identifier = Field(default_factory=lambda: new_id("run"))
    scenario: ScenarioDefinition
    plan: MissionPlan
    simulator: Literal["python", "unreal"] = "python"
    simulator_version: str
    status: RunStatus = RunStatus.QUEUED
    synthetic: bool = True
    created_at: UtcDatetime = Field(default_factory=utcnow)
    simulation_epoch: UtcDatetime
    started_at: UtcDatetime | None = None
    ended_at: UtcDatetime | None = None
    detector: ModelIdentity
    risk_model: ModelIdentity
    sim_s: float = Field(default=0, ge=0)
    failure: str | None = None


class MissionCommand(Contract):
    id: Identifier = Field(default_factory=lambda: new_id("cmd"))
    run_id: Identifier
    drone_id: Identifier
    action: Literal["start", "investigate", "resume", "return", "stop"]
    target: GeoPoint | None = None
    incident_id: Identifier | None = None
    ttl_s: int = Field(default=30, ge=1, le=120)


class CommandAcknowledgement(Contract):
    command: MissionCommand
    issued_at: UtcDatetime = Field(default_factory=utcnow)
    expires_at: UtcDatetime
    updated_at: UtcDatetime
    state: Literal["pending", "accepted", "applied", "rejected", "expired", "failed"]
    reason: str = ""


class MissionEvent(Contract):
    id: Identifier = Field(default_factory=lambda: new_id("event"))
    run_id: Identifier
    sim_s: float = Field(ge=0)
    recorded_at: UtcDatetime = Field(default_factory=utcnow)
    kind: str
    data: dict[str, JsonValue] = Field(default_factory=dict)


class SensorHealth(Contract):
    sensor: SensorType
    status: Literal["good", "degraded", "stale", "unavailable"]
    reason: str
    expected_interval_s: int
    last_capture_at: UtcDatetime | None = None
    expected: int = 0
    received: int = 0
    missing: int = 0
    dropout: int = 0
    invalid: int = 0


class RecordedObservation(Contract):
    run_id: Identifier
    observation: Observation
    arrived_at: UtcDatetime
    capture_sim_s: float = Field(ge=0)
    available_sim_s: float = Field(ge=0)


class IncidentEvidence(Contract):
    run_id: Identifier
    alert: Alert
    location: GeoPoint
    first_observed_at: UtcDatetime
    last_observed_at: UtcDatetime
    detection: Detection
    measurement: Measurement | None = None
    observation_id: str
    image_uri: str | None = None
    health: list[SensorHealth]
    risk_model_version: str
    explanation: str


class BenchmarkResult(Contract):
    schema_version: Literal["aero.benchmark/1"] = "aero.benchmark/1"
    id: Identifier = Field(default_factory=lambda: new_id("benchmark"))
    scenario: ScenarioDefinition
    additional_scenarios: list[ScenarioDefinition] = Field(default_factory=list, max_length=4)
    seeds: list[int]
    plans: list[MissionPlan]
    run_ids: list[str] = Field(default_factory=list)
    status: Literal["queued", "running", "completed", "failed"] = "queued"
    created_at: UtcDatetime = Field(default_factory=utcnow)
    finished_at: UtcDatetime | None = None
    results: list[dict[str, JsonValue]] = Field(default_factory=list)
    failure: str | None = None
