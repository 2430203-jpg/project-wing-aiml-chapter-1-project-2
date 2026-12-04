"""Export and read reproducible training histories using the production observation schema."""
from __future__ import annotations

import random
from collections.abc import Iterable, Iterator
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal

from aerosentinel_schemas import SCHEMA_VERSION, GeoPoint, HazardType, Observation, SensorType
from pydantic import BaseModel, Field, TypeAdapter

from aerosentinel.datagen.generator import GroundTruth, generate_history

Partition = Literal["train", "validation", "test"]
PARTITIONS: tuple[Partition, ...] = ("train", "validation", "test")
HAZARDS = (HazardType.FLOOD, HazardType.FIRE)
TRUTH_ROW = TypeAdapter(GroundTruth)
READING_ALIASES = {
    "rain_mm_h": "rainfall_mm_per_hour",
    "soil_moisture": "soil_moisture_fraction",
    "water_level_m": "water_depth_m",
    "temperature_c": "air_temperature_c",
    "wind_speed_m_s": "wind_speed_mps",
}


class HistorySplit(BaseModel):
    seeds: list[int]
    observation_count: int = 0
    label_count: int = 0
    positive_zone_days: dict[HazardType, int] = Field(default_factory=dict)


class HistoryManifest(BaseModel):
    format: Literal["aerosentinel.synthetic-history/1"] = "aerosentinel.synthetic-history/1"
    observation_schema_version: str = SCHEMA_VERSION
    simulation_only: Literal[True] = True
    first_day_utc: date
    days_per_scenario: int = Field(ge=1)
    zones_per_scenario: int = Field(ge=1)
    origin: GeoPoint
    sensors: list[SensorType]
    hazards: list[HazardType]
    splits: dict[Partition, HistorySplit]


def _scenario_path(root: Path, split: Partition, seed: int) -> Path:
    return root / split / f"seed-{seed}"


def export_history(
    output: Path,
    *,
    days: int = 180,
    seeds: int = 12,
    zones_per_seed: int = 5,
    seed: int = 42,
    start: date = date(2026, 1, 1),
) -> HistoryManifest:
    """Write one scenario at a time. Publish the manifest after all partitions finish."""
    if days < 1 or zones_per_seed < 1 or seeds < 3 or not 0 <= seed <= 2**63 - seeds:
        raise ValueError("Use positive days and zones, at least three seeds, and scenario seeds in nonnegative int64 range.")
    if days > (date.max - start).days + 1:
        raise ValueError("The date range extends beyond the UTC calendar.")

    # Reserve the destination before writing so a repeated or simultaneous run cannot overwrite it.
    output.mkdir(parents=True, exist_ok=False)
    scenario_seeds = list(range(seed, seed + seeds))
    random.Random(seed).shuffle(scenario_seeds)
    holdout_size = max(1, seeds // 5)
    split_seeds = (
        sorted(scenario_seeds[2 * holdout_size:]),
        sorted(scenario_seeds[:holdout_size]),
        sorted(scenario_seeds[holdout_size:2 * holdout_size]),
    )
    origin = GeoPoint(lat=27.05, lon=88.26)
    manifest = HistoryManifest(
        first_day_utc=start,
        days_per_scenario=days,
        zones_per_scenario=zones_per_seed,
        origin=origin,
        sensors=[],
        hazards=list(HAZARDS),
        splits={
            split: HistorySplit(seeds=ids, positive_zone_days=dict.fromkeys(HAZARDS, 0))
            for split, ids in zip(PARTITIONS, split_seeds, strict=True)
        },
    )
    start_utc = datetime.combine(start, time.min, tzinfo=timezone.utc)
    for split in PARTITIONS:
        stats = manifest.splits[split]
        for scenario_seed in stats.seeds:
            region = f"synthetic-valley-{scenario_seed}"
            zones = [f"{region}/z-{index:02}" for index in range(1, zones_per_seed + 1)]
            rows, labels = generate_history(region, zones, origin, days=days, start=start_utc, seed=scenario_seed)
            folder = _scenario_path(output, split, scenario_seed)
            folder.mkdir(parents=True)
            with (folder / "observations.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
                for row in rows:
                    measurements = {READING_ALIASES.get(key, key): value for key, value in row.readings.items()}
                    stream.write(row.model_copy(update={"readings": measurements}).model_dump_json() + "\n")
            with (folder / "ground_truth.jsonl").open("wb") as stream:
                for label in labels:
                    stream.write(TRUTH_ROW.dump_json(label) + b"\n")
                    for hazard in HAZARDS:
                        stats.positive_zone_days[hazard] += int(label.labels[hazard])
            if not manifest.sensors:
                manifest.sensors = sorted({row.sensor for row in rows})
            stats.observation_count += len(rows)
            stats.label_count += len(labels)
    temporary = output / "manifest.json.tmp"
    temporary.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")
    temporary.replace(output / "manifest.json")
    return manifest


def read_manifest(root: Path) -> HistoryManifest:
    manifest = HistoryManifest.model_validate_json((root / "manifest.json").read_bytes())
    seeds = [seed for split in manifest.splits.values() for seed in split.seeds]
    if set(manifest.splits) != set(PARTITIONS) or any(not split.seeds for split in manifest.splits.values()):
        raise ValueError("History requires nonempty train, validation, and test partitions.")
    if len(seeds) != len(set(seeds)) or any(not 0 <= seed < 2**63 for seed in seeds):
        raise ValueError("Scenario seeds must be unique across partitions and within int64 range.")
    if set(manifest.hazards) != set(HAZARDS):
        raise ValueError("This synthetic trainer expects flood and fire labels.")
    if not manifest.sensors or len(set(manifest.sensors)) != len(manifest.sensors):
        raise ValueError("History requires a nonempty list of distinct sensors.")
    return manifest


def read_histories(
    root: Path, manifest: HistoryManifest, splits: Iterable[Partition] = PARTITIONS,
) -> Iterator[tuple[int, list[Observation], list[GroundTruth]]]:
    """Yield the exact observations and labels used by the training pipeline."""
    expected_days = manifest.days_per_scenario * manifest.zones_per_scenario
    sensors = set(manifest.sensors)
    hazards = set(manifest.hazards)
    start = datetime.combine(manifest.first_day_utc, time(hour=6), tzinfo=timezone.utc)
    for split in splits:
        for seed in manifest.splits[split].seeds:
            folder = _scenario_path(root, split, seed)
            with (folder / "observations.jsonl").open("rb") as stream:
                rows = [Observation.model_validate_json(line) for line in stream]
            with (folder / "ground_truth.jsonl").open("rb") as stream:
                labels = [TRUTH_ROW.validate_json(line) for line in stream]
            if len(rows) != expected_days * len(manifest.sensors) or len(labels) != expected_days:
                raise ValueError(f"History in {folder} has missing or extra observations or labels.")
            region = f"synthetic-valley-{seed}"
            label_keys = {(label.zone_id, label.timestamp) for label in labels}
            if (
                len(label_keys) != expected_days
                or len({label.zone_id for label in labels}) != manifest.zones_per_scenario
                or any(
                    label.region_id != region
                    or not 0 <= label.day < manifest.days_per_scenario
                    or label.timestamp != start + timedelta(days=label.day)
                    or label.labels.keys() != hazards
                    for label in labels
                )
            ):
                raise ValueError(f"History in {folder} has duplicate or misaligned daily labels.")
            observation_keys = {(row.zone_id, row.timestamp, row.sensor) for row in rows}
            if len(observation_keys) != len(rows) or any(
                row.region_id != region or row.sensor not in sensors or (row.zone_id, row.timestamp) not in label_keys
                for row in rows
            ):
                raise ValueError(f"History in {folder} has duplicate or misaligned observations.")
            yield seed, rows, labels
