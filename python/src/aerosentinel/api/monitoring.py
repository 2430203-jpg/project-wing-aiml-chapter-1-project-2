"""Declared monitoring coverage and forecast sources for the regional dashboard."""
from __future__ import annotations

import math
from datetime import timedelta
from typing import Literal

from aerosentinel_schemas import Observation, RiskScore, SensorType
from pydantic import BaseModel

from aerosentinel.intelligence.risk import DEFAULT_SOIL_MOISTURE, BaselineRiskModel, LandslideRiskModel
from aerosentinel.storage.repository import Repository

# The live Unreal watcher uses this feed ID for the five authored L_AeroValley zones.
VALLEY_REGION = "darjeeling-live"
VALLEY_ZONES = {
    f"{VALLEY_REGION}/z-forest": "Forest",
    f"{VALLEY_REGION}/z-riverfloodplain": "River and Floodplain",
    f"{VALLEY_REGION}/z-village": "Village",
    f"{VALLEY_REGION}/z-hilly": "Hilly Region",
    f"{VALLEY_REGION}/z-industrial": "Industrial Region",
}
VALLEY_UNASSIGNED = {f"{VALLEY_REGION}/z-none", f"{VALLEY_REGION}/z-unassigned"}
_RAIN_CHANNELS = {
    SensorType.WEATHER: "precipitation_mm_per_hour",
    SensorType.RAINFALL: "rainfall_mm_per_hour",
}
# Relative training factors for the authored map. Hilly contains the simulated failure slope.
_TERRAIN_SUSCEPTIBILITY = {
    f"{VALLEY_REGION}/z-forest": 0.45,
    f"{VALLEY_REGION}/z-riverfloodplain": 0.25,
    f"{VALLEY_REGION}/z-village": 0.35,
    f"{VALLEY_REGION}/z-hilly": 0.9,
    f"{VALLEY_REGION}/z-industrial": 0.2,
}
_LANDSLIDE_SAMPLE_WINDOW = timedelta(seconds=120)


class MonitoringArea(BaseModel):
    zone_id: str
    label: str


class MonitoringRegion(BaseModel):
    region_id: str
    label: str
    areas: list[MonitoringArea]


class LandslideEvidence(BaseModel):
    rainfall_mm_h: float
    rainfall_source: Literal["area", "valley"]
    soil_moisture_fraction: float | None
    terrain_susceptibility: float


class AreaForecast(MonitoringArea):
    source: Literal["area_readings", "shared_rainfall", "awaiting_readings"]
    forecasts: list[RiskScore]
    landslide_evidence: LandslideEvidence | None = None


def monitoring_areas(repository: Repository, region_id: str) -> list[MonitoringArea]:
    labels = dict(VALLEY_ZONES) if region_id == VALLEY_REGION else {}
    for zone_id in repository.zones(region_id):
        if zone_id not in labels and zone_id not in VALLEY_UNASSIGNED:
            slug = zone_id.rsplit("/", 1)[-1].removeprefix("z-")
            labels[zone_id] = slug.replace("-", " ").title()
    return [MonitoringArea(zone_id=zone, label=label) for zone, label in labels.items()]


def monitoring_regions(repository: Repository) -> list[MonitoringRegion]:
    region_ids = [VALLEY_REGION, *(key for key in repository.regions() if key != VALLEY_REGION)]
    return [
        MonitoringRegion(
            region_id=key, label="Darjeeling Highlands" if key == VALLEY_REGION else key,
            areas=monitoring_areas(repository, key),
        )
        for key in region_ids
    ]


def measured_valley_rain(row: Observation) -> float | None:
    if row.region_id != VALLEY_REGION or (row.zone_id not in VALLEY_ZONES and row.zone_id not in VALLEY_UNASSIGNED):
        return None
    channel = _RAIN_CHANNELS.get(row.sensor)
    rainfall = row.readings.get(channel) if channel else None
    return rainfall if rainfall is not None and math.isfinite(rainfall) and rainfall >= 0 else None


def _latest_valley_rain(repository: Repository, patrol_id: str | None) -> tuple[Observation, float] | None:
    # Both native rain channels reflect the same weather director. Keep one patrol when possible,
    # since Unreal restarts its simulated UTC clock on the next play session.
    samples = (
        (row, rainfall)
        for sensor in _RAIN_CHANNELS
        for row in repository.observations_for_region(VALLEY_REGION, sensor=sensor, patrol_id=patrol_id, limit=30)
        if (rainfall := measured_valley_rain(row)) is not None
    )
    return max(samples, key=lambda sample: sample[0].timestamp, default=None)


def _landslide_forecast(
    repository: Repository, zone: str, rain: Observation, rainfall: float, model: LandslideRiskModel,
) -> tuple[RiskScore, LandslideEvidence]:
    # Rain is shared across the simulated valley. Soil wetness stays local to the area.
    soil_readings = repository.observations_for_region(
        VALLEY_REGION, zone_id=zone, sensor=SensorType.SOIL_MOISTURE, patrol_id=rain.patrol_id, limit=30,
    )
    soil = next(
        (value for row in soil_readings if abs(row.timestamp - rain.timestamp) <= _LANDSLIDE_SAMPLE_WINDOW
         if (value := row.readings.get("soil_moisture_fraction")) is not None and 0 <= value <= 1),
        None,
    )
    susceptibility = _TERRAIN_SUSCEPTIBILITY[zone]
    evidence = LandslideEvidence(
        rainfall_mm_h=rainfall, rainfall_source="area" if rain.zone_id == zone else "valley",
        soil_moisture_fraction=soil, terrain_susceptibility=susceptibility,
    )
    risk = model.predict(
        VALLEY_REGION, zone, rain.timestamp, soil_moisture=soil if soil is not None else DEFAULT_SOIL_MOISTURE,
        rain_mm_h=rainfall, terrain_susceptibility=susceptibility,
    )
    return risk, evidence


def forecast_coverage(repository: Repository, region_id: str, weather_patrol: str | None = None) -> list[AreaForecast]:
    by_zone: dict[str, list[RiskScore]] = {}
    for risk in repository.latest_risk(region_id):
        by_zone.setdefault(risk.zone_id, []).append(risk)
    areas = monitoring_areas(repository, region_id)
    model = BaselineRiskModel()
    slide_model = LandslideRiskModel()
    shared_rain = _latest_valley_rain(repository, weather_patrol) if region_id == VALLEY_REGION else None
    coverage = []
    for area in areas:
        forecasts = by_zone.get(area.zone_id, [])
        if forecasts:
            source = "area_readings"
        elif shared_rain is not None and area.zone_id in VALLEY_ZONES:
            source = "shared_rainfall"
            rain, rainfall = shared_rain
            forecasts = [model.predict(
                region_id, area.zone_id, rain.timestamp, soil_moisture=DEFAULT_SOIL_MOISTURE,
                rain_mm_h=rainfall, level_slope_m_per_day=0,
            )]
        else:
            source = "awaiting_readings"
        evidence = None
        if shared_rain is not None and area.zone_id in _TERRAIN_SUSCEPTIBILITY:
            landslide, evidence = _landslide_forecast(repository, area.zone_id, *shared_rain, slide_model)
            forecasts = [risk for risk in forecasts if risk.hazard != landslide.hazard] + [landslide]
        coverage.append(AreaForecast(
            **area.model_dump(), source=source, forecasts=forecasts, landslide_evidence=evidence,
        ))
    return coverage
