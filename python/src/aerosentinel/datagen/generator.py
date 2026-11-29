"""Seeded synthetic flood/fire histories using production Observation contracts."""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from aerosentinel_schemas import GeoPoint, HazardType, Observation, SensorType


@dataclass(frozen=True)
class GroundTruth:
    """Binary hazard labels aligned with each zone's daily observations."""

    region_id: str
    zone_id: str
    day: int
    timestamp: datetime
    labels: dict[HazardType, bool]

    @property
    def flood(self) -> bool:
        return self.labels[HazardType.FLOOD]

    @property
    def fire(self) -> bool:
        return self.labels[HazardType.FIRE]


def _zone_rng(seed: int, zone: str) -> random.Random:
    key = f"{seed}|{zone}".encode()
    value = int.from_bytes(hashlib.sha256(key).digest()[:8], "big")
    return random.Random(value)


def _observation_id(seed: int, zone: str, day: int, sensor: SensorType) -> str:
    key = f"{seed}|{zone}|{day}|{sensor.value}".encode()
    return f"synthetic-{hashlib.sha256(key).hexdigest()[:16]}"


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def generate_history(
    region_id: str,
    zones: list[str],
    origin: GeoPoint,
    days: int = 180,
    start: datetime = datetime(2026, 1, 1, tzinfo=timezone.utc),
    seed: int = 0,
) -> tuple[list[Observation], list[GroundTruth]]:
    """Generate daily sensor captures and matching flood/fire labels per zone."""
    observations: list[Observation] = []
    truth: list[GroundTruth] = []
    sensors = (
        SensorType.RAINFALL,
        SensorType.SOIL_MOISTURE,
        SensorType.WATER_LEVEL,
        SensorType.WEATHER,
        SensorType.THERMAL,
        SensorType.RGB,
    )

    for zone in zones:
        rng = _zone_rng(seed, zone)
        soil, level = 0.42, 0.18
        flood_left = fire_left = 0
        flood_peak = fire_peak = 0.0
        for day in range(days):
            date = start + timedelta(days=day)
            day_of_year = date.timetuple().tm_yday
            season = 0.5 + 0.5 * math.sin(2 * math.pi * (day_of_year - 60) / 365)
            temperature = 18 + 14 * (1 - season) + 2.5 * math.sin(2 * math.pi * day / 365)
            temperature += rng.gauss(0, 1.8)
            rain = max(0.0, rng.gauss(2 + 14 * season, 4.5))
            if rng.random() < 0.06:
                rain += rng.uniform(10, 28)
            humidity = _clamp(34 + 52 * season - max(0.0, temperature - 27) * 0.5 + rng.gauss(0, 4), 12, 100)
            wind = _clamp(rng.gauss(3.2 + 1.5 * (1 - season), 1.2), 0.2, 14)

            soil = _clamp(
                0.94 * soil + 0.006 * rain - 0.014 - max(0.0, temperature - 28) * 0.001
                + rng.gauss(0, 0.012),
                0.03,
                0.98,
            )
            level = max(0.02, 0.88 * level + 0.008 * rain + 0.12 * max(0.0, soil - 0.68) + rng.gauss(0, 0.012))

            if flood_left == 0 and soil > 0.68 and rain > 11 and rng.random() < 0.16:
                flood_left = rng.randint(2, 5)
                flood_peak = rng.uniform(0.7, 1.0)
            flood_intensity = flood_peak * min(1.0, flood_left / 2) if flood_left else 0.0
            if flood_left:
                level += 1.15 * flood_intensity
                flood_left -= 1

            if fire_left == 0 and soil < 0.34 and temperature > 27 and humidity < 58 and rng.random() < 0.20:
                fire_left = rng.randint(2, 4)
                fire_peak = rng.uniform(0.65, 1.0)
            fire_intensity = fire_peak * min(1.0, fire_left / 2) if fire_left else 0.0
            if fire_left:
                fire_left -= 1

            timestamp = date.replace(hour=6, minute=0, second=0, microsecond=0)
            readings_by_sensor = {
                SensorType.RAINFALL: {"rain_mm_h": rain},
                SensorType.SOIL_MOISTURE: {"soil_moisture": soil},
                SensorType.WATER_LEVEL: {"water_level_m": level},
                SensorType.WEATHER: {
                    "temperature_c": temperature,
                    "humidity_pct": humidity,
                    "wind_speed_m_s": wind,
                },
                SensorType.THERMAL: {
                    "surface_temp_c": temperature + 380 * fire_intensity + rng.gauss(0, 1.5),
                },
                SensorType.RGB: {
                    "smoke_density": max(0.0, 110 * fire_intensity + rng.gauss(1.5, 1.5)),
                    "fire_area_m2": 450 * fire_intensity,
                },
            }
            for sensor in sensors:
                observations.append(
                    Observation(
                        id=_observation_id(seed, zone, day, sensor),
                        region_id=region_id,
                        zone_id=zone,
                        patrol_id=f"synthetic-{seed}-{zone}-{day}",
                        sensor=sensor,
                        timestamp=timestamp,
                        position=origin,
                        readings=readings_by_sensor[sensor],
                    )
                )
            truth.append(
                GroundTruth(
                    region_id=region_id,
                    zone_id=zone,
                    day=day,
                    timestamp=timestamp,
                    labels={
                        HazardType.FLOOD: flood_intensity > 0,
                        HazardType.FIRE: fire_intensity > 0,
                    },
                )
            )

    return observations, truth
