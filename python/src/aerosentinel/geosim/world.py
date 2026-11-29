"""Seeded lightweight hazard worlds for local end-to-end simulation."""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from aerosentinel_schemas import BoundingBox, GeoPoint, HazardType, SensorType
from aerosentinel_schemas.geo import haversine_m


class World(Protocol):
    def sample(self, point: GeoPoint, t: datetime, sensors: list[SensorType]) -> dict[SensorType, dict[str, float]]: ...
    def zone_of(self, point: GeoPoint) -> str: ...
    def ground_truth(self, point: GeoPoint, t: datetime) -> dict[HazardType, float]: ...


def _sample_rng(seed: int, point: GeoPoint, t: datetime, channel: str) -> random.Random:
    key = f"{seed}|{point.lat:.7f}|{point.lon:.7f}|{t.isoformat()}|{channel}"
    seed_value = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big")
    return random.Random(seed_value)


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def _weather(point: GeoPoint, t: datetime, seed: int) -> dict[str, float]:
    rng = _sample_rng(seed, point, t, "weather")
    day = t.timetuple().tm_yday
    hour = t.hour + t.minute / 60
    seasonal = 0.5 + 0.5 * math.sin(2 * math.pi * (day - 60) / 365)
    local = math.sin(math.radians(point.lat * 7 + point.lon * 3))
    temperature = 24 + 9 * (1 - seasonal) + 2 * math.sin(2 * math.pi * (hour - 9) / 24) + local
    humidity = _clamp(38 + 48 * seasonal + 5 * math.sin(2 * math.pi * hour / 24) + rng.gauss(0, 3), 10, 100)
    wind = _clamp(2.5 + 2 * abs(math.sin(2 * math.pi * (day + hour / 24) / 5)) + rng.gauss(0, 0.7), 0, 20)
    return {
        "temperature_c": temperature,
        "humidity_pct": humidity,
        "wind_speed_m_s": wind,
    }


@dataclass
class GridZones:
    region_id: str
    area: BoundingBox
    rows: int = 3
    cols: int = 3

    def zone_of(self, p: GeoPoint) -> str:
        r = min(self.rows - 1, max(0, int((p.lat - self.area.south) / (self.area.north - self.area.south) * self.rows)))
        c = min(self.cols - 1, max(0, int((p.lon - self.area.west) / (self.area.east - self.area.west) * self.cols)))
        return f"{self.region_id}/z-{r}{c}"


@dataclass
class FloodWorld:
    """Growing flood with deterministic rain, soil, water, and weather readings."""

    zones: GridZones
    flood_center: GeoPoint
    start: datetime
    growth_m_per_hour: float = 200.0
    max_depth_m: float = 2.5
    noise_sd: float = 0.02
    seed: int = 0

    def radius_m(self, t: datetime) -> float:
        return max(0.0, (t - self.start).total_seconds() / 3600 * self.growth_m_per_hour)

    def true_depth(self, p: GeoPoint, t: datetime) -> float:
        radius, distance = self.radius_m(t), haversine_m(p, self.flood_center)
        if radius <= 0 or distance >= radius:
            return 0.0
        return self.max_depth_m * (1 - distance / radius)

    def ground_truth(self, point: GeoPoint, t: datetime) -> dict[HazardType, float]:
        depth = self.true_depth(point, t)
        return {HazardType.FLOOD: depth} if depth > 0 else {}

    def zone_of(self, p: GeoPoint) -> str:
        return self.zones.zone_of(p)

    def sample(
        self, point: GeoPoint, t: datetime, sensors: list[SensorType]
    ) -> dict[SensorType, dict[str, float]]:
        weather = _weather(point, t, self.seed)
        hour = t.hour + t.minute / 60
        day = t.timetuple().tm_yday
        seasonal = 0.5 + 0.5 * math.sin(2 * math.pi * (day - 60) / 365)
        storm = math.sin(2 * math.pi * (t.timestamp() / 86400) / 4)
        rain_rng = _sample_rng(self.seed, point, t, "rain")
        rain = max(0.0, 2 + 23 * seasonal + 9 * storm + rain_rng.gauss(0, 2))
        distance = haversine_m(point, self.flood_center)
        soil = _clamp(0.34 + 0.43 * seasonal + 0.12 * math.exp(-distance / 1000)
                      + 0.03 * math.sin(2 * math.pi * hour / 24), 0.05, 0.98)
        depth = self.true_depth(point, t)
        out: dict[SensorType, dict[str, float]] = {}
        for sensor in sensors:
            rng = _sample_rng(self.seed, point, t, sensor.value)
            if sensor is SensorType.WATER_LEVEL:
                baseline = 0.08 + 0.004 * rain + 0.18 * max(0.0, soil - 0.65)
                out[sensor] = {"water_level_m": max(0.0, depth + baseline + rng.gauss(0, self.noise_sd))}
            elif sensor is SensorType.RAINFALL:
                out[sensor] = {"rain_mm_h": max(0.0, rain + rng.gauss(0, 0.5))}
            elif sensor is SensorType.SOIL_MOISTURE:
                out[sensor] = {"soil_moisture": _clamp(soil + rng.gauss(0, 0.015), 0, 1)}
            elif sensor is SensorType.WEATHER:
                out[sensor] = weather
            else:
                out[sensor] = {}
        return out


@dataclass
class FireWorld:
    """Spreading, decaying fire with thermal, smoke, and dry-weather signals."""

    zones: GridZones
    fire_center: GeoPoint
    start: datetime
    growth_m_per_hour: float = 90.0
    max_radius_m: float = 1800.0
    max_intensity: float = 1.0
    duration_hours: float = 30.0
    seed: int = 0

    def radius_m(self, t: datetime) -> float:
        elapsed = (t - self.start).total_seconds() / 3600
        if elapsed < 0 or elapsed > self.duration_hours:
            return 0.0
        return min(self.max_radius_m, 12.0 + elapsed * self.growth_m_per_hour)

    def true_intensity(self, point: GeoPoint, t: datetime) -> float:
        radius, distance = self.radius_m(t), haversine_m(point, self.fire_center)
        if radius <= 0 or distance >= radius:
            return 0.0
        elapsed = max(0.0, (t - self.start).total_seconds() / 3600)
        spatial_factor = 1 - distance / radius
        temporal_factor = max(0.25, 1 - 0.55 * elapsed / max(self.duration_hours, 0.01))
        return _clamp(self.max_intensity * spatial_factor * temporal_factor, 0, 1)

    def ground_truth(self, point: GeoPoint, t: datetime) -> dict[HazardType, float]:
        intensity = self.true_intensity(point, t)
        return {HazardType.FIRE: intensity} if intensity > 0 else {}

    def zone_of(self, p: GeoPoint) -> str:
        return self.zones.zone_of(p)

    def sample(
        self, point: GeoPoint, t: datetime, sensors: list[SensorType]
    ) -> dict[SensorType, dict[str, float]]:
        weather = _weather(point, t, self.seed)
        intensity = self.true_intensity(point, t)
        out: dict[SensorType, dict[str, float]] = {}
        for sensor in sensors:
            rng = _sample_rng(self.seed, point, t, sensor.value)
            if sensor is SensorType.WEATHER:
                out[sensor] = weather
            elif sensor is SensorType.SOIL_MOISTURE:
                drought = _clamp((34 - weather["humidity_pct"]) / 60, 0, 0.55)
                out[sensor] = {"soil_moisture": _clamp(0.58 - drought + rng.gauss(0, 0.025), 0.03, 0.9)}
            elif sensor is SensorType.RAINFALL:
                rain = max(0.0, 3 + 10 * math.sin(2 * math.pi * (t.timetuple().tm_yday - 60) / 365))
                out[sensor] = {"rain_mm_h": max(0.0, rain + rng.gauss(0, 1))}
            elif sensor is SensorType.THERMAL:
                surface_temp = weather["temperature_c"] + intensity * 520 + rng.gauss(0, 2)
                out[sensor] = {"surface_temp_c": max(-30.0, surface_temp)}
            elif sensor is SensorType.RGB:
                out[sensor] = {
                    "smoke_density": max(0.0, intensity * 120 + rng.gauss(1.5, 1.0)),
                    "fire_area_m2": max(0.0, math.pi * self.radius_m(t) ** 2 * intensity * 0.35),
                }
            else:
                out[sensor] = {}
        return out
