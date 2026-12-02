"""D4: risk prediction. Baseline (no ML deps) + LSTM/XGBoost slots."""
from __future__ import annotations

import math
from datetime import datetime

from aerosentinel_schemas import HazardType, RiskScore

DEFAULT_SOIL_MOISTURE = 0.3


class BaselineRiskModel:
    """Logistic blend of soil saturation, rainfall and water-level slope. Replace with trained models."""
    version = "baseline-0.1"

    def predict(self, region_id: str, zone_id: str, ts: datetime, *, soil_moisture: float,
                rain_mm_h: float, level_slope_m_per_day: float, horizon_hours: int = 24) -> RiskScore:
        drivers = {"soil_moisture": 6.0 * (soil_moisture - 0.6), "rain": 0.15 * (rain_mm_h - 8),
                   "level_slope": 4.0 * level_slope_m_per_day}
        logit = max(-60.0, min(60.0, sum(drivers.values())))
        score = 1 / (1 + math.exp(-logit))
        return RiskScore(region_id=region_id, zone_id=zone_id, hazard=HazardType.FLOOD, score=score,
                         horizon_hours=horizon_hours, model_version=self.version, timestamp=ts, drivers=drivers)


class LandslideRiskModel:
    """Relative slope-failure risk for the training map under the current measured conditions."""

    version = "landslide-training-0.1"

    def predict(
        self, region_id: str, zone_id: str, ts: datetime, *, soil_moisture: float,
        rain_mm_h: float, terrain_susceptibility: float,
    ) -> RiskScore:
        drivers = {
            "rainfall": 0.11 * min(rain_mm_h, 60.0),
            "soil_moisture": 4.0 * (soil_moisture - DEFAULT_SOIL_MOISTURE),
            "terrain_susceptibility": 2.4 * terrain_susceptibility,
        }
        score = 1 / (1 + math.exp(3.6 - sum(drivers.values())))
        return RiskScore(
            region_id=region_id, zone_id=zone_id, hazard=HazardType.LANDSLIDE, score=score,
            horizon_hours=24, model_version=self.version, timestamp=ts, drivers=drivers,
        )
