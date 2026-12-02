"""Connect validated observations to detection, baseline risk, and alerts."""
from __future__ import annotations

import math
from collections.abc import Iterable

from aerosentinel_schemas import Alert, Observation, RiskScore

from aerosentinel.intelligence.alerts import AlertEngine
from aerosentinel.intelligence.risk import DEFAULT_SOIL_MOISTURE, BaselineRiskModel
from aerosentinel.perception.detection import Detector, ThresholdDetector
from aerosentinel.perception.measurement import measure
from aerosentinel.storage.repository import Repository

_WATER_KEYS = ("water_depth_m", "water_level_m")
_SOIL_KEYS = ("soil_moisture_fraction", "soil_moisture")
_RAIN_KEYS = ("rainfall_mm_per_hour", "precipitation_mm_per_hour", "rain_mm_h")


def _latest_value(observations: Iterable[Observation], keys: tuple[str, ...]) -> float | None:
    for observation in observations:
        for key in keys:
            value = observation.readings.get(key)
            if value is not None and math.isfinite(value):
                return value
    return None


class ObservationProcessor:
    """Run the deterministic perception/risk baseline as observations arrive."""

    def __init__(
        self,
        repository: Repository,
        *,
        detector: Detector | None = None,
        risk_model: BaselineRiskModel | None = None,
        alerts: AlertEngine | None = None,
    ) -> None:
        self.repository = repository
        self.detector = detector or ThresholdDetector()
        self.risk_model = risk_model or BaselineRiskModel()
        self.alerts = alerts or AlertEngine(repository)

    def process(
        self, observations: list[Observation], *, inference_errors: list[dict[str, str]] | None = None,
    ) -> tuple[list[RiskScore], list[Alert]]:
        created_alerts: dict[str, Alert] = {}
        zones = {(item.region_id, item.zone_id) for item in observations}
        for observation in observations:
            try:
                detections = self.detector.detect(observation)
            except Exception as exc:
                if inference_errors is None:
                    raise
                inference_errors.append({"observation_id": observation.id, "reason": str(exc)})
                continue
            for detection in detections:
                alert = self.alerts.on_detection(
                    detection,
                    observation.region_id,
                    observation.zone_id,
                    measurement=measure(detection, observation),
                )
                created_alerts[alert.id] = alert

        risk_scores: list[RiskScore] = []
        for region_id, zone_id in sorted(zones):
            history = self.repository.observations_for_region(
                region_id, zone_id=zone_id, limit=500,
            )
            history.sort(key=lambda item: item.timestamp)
            if not history:
                continue

            water_samples = []
            for item in history:
                value = next(
                    (
                        item.readings[key]
                        for key in _WATER_KEYS
                        if key in item.readings and math.isfinite(item.readings[key])
                    ),
                    None,
                )
                if value is not None:
                    water_samples.append((item.timestamp, value))
            level_slope = 0.0
            if len(water_samples) >= 2:
                previous_time, previous_level = water_samples[-2]
                latest_time, latest_level = water_samples[-1]
                elapsed_days = (latest_time - previous_time).total_seconds() / 86400
                if elapsed_days > 0:
                    level_slope = (latest_level - previous_level) / elapsed_days

            soil = _latest_value(reversed(history), _SOIL_KEYS)
            rainfall = _latest_value(reversed(history), _RAIN_KEYS)
            if soil is None and rainfall is None and not water_samples:
                continue

            latest = history[-1]
            risk = self.risk_model.predict(
                region_id,
                zone_id,
                latest.timestamp,
                soil_moisture=soil if soil is not None else DEFAULT_SOIL_MOISTURE,
                rain_mm_h=rainfall if rainfall is not None else 0.0,
                level_slope_m_per_day=level_slope,
            )
            self.repository.add_risk(risk)
            risk_scores.append(risk)
            alert = self.alerts.on_risk(risk)
            if alert is not None:
                created_alerts[alert.id] = alert

        return risk_scores, list(created_alerts.values())
