"""Connect validated observations to detection, baseline risk, and alerts."""
from __future__ import annotations

import math
from collections.abc import Iterable

from aerosentinel_schemas import Alert, GeoPoint, Observation, RiskScore
from aerosentinel_schemas.geo import haversine_m

from aerosentinel.intelligence.alerts import AlertEngine
from aerosentinel.intelligence.anomaly_history import AnomalyHistory
from aerosentinel.intelligence.image_anomaly import ImageAnomalyDetector
from aerosentinel.intelligence.image_temporal import ImageTemporalDetector
from aerosentinel.intelligence.risk import DEFAULT_SOIL_MOISTURE, BaselineRiskModel
from aerosentinel.perception.detection import Detector, ThresholdDetector
from aerosentinel.perception.measurement import (
    load_observation_image,
    measure,
    measure_image_hazards,
)
from aerosentinel.perception.measurement_history import MeasurementHistory
from aerosentinel.storage.image_store import ImageStore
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
        images: ImageStore | None = None,
        anomaly_detector: ImageAnomalyDetector | None = None,

    ) -> None:
        self.repository = repository
        self.detector = detector or ThresholdDetector()
        self.risk_model = risk_model or BaselineRiskModel()
        self.alerts = alerts or AlertEngine(repository)
        # Image storage and D2 measurement history
        self.images = images
        self.measurement_history = MeasurementHistory(max_samples=500)
        # D3 statistical anomaly detector
        self.anomaly_detector = anomaly_detector
        self.anomaly_history = AnomalyHistory(max_samples=500)
        # D3 temporal anomaly detector
        self.temporal_detector = ImageTemporalDetector()
    # Analyse geographically comparable historical measurements
    def analyse_temporal_history(
        self,
        region_id,
        zone_id,
        patrol_id,
        hazard,
        model_version,
        max_distance_m=5.0,
        max_altitude_difference_m=2.0
    ):

        thresholds = [
            max_distance_m,
            max_altitude_difference_m
        ]

        if any(
            not math.isfinite(value) or value < 0
            for value in thresholds
        ):
            raise ValueError("Invalid spatial thresholds")

        records = self.measurement_history.get_history(
            region_id,
            zone_id,
            patrol_id,
            hazard,
            model_version
        )

        comparable_records = []
        reference = None

        if records:

            # Use the latest observation as the reference position
            reference = records[-1]

            reference_position = GeoPoint(
                lat=reference["latitude"],
                lon=reference["longitude"],
                alt_m=reference["altitude_m"]
            )

            for record in records:

                position = GeoPoint(
                    lat=record["latitude"],
                    lon=record["longitude"],
                    alt_m=record["altitude_m"]
                )

                horizontal_distance = haversine_m(
                    reference_position,
                    position
                )

                altitude_difference = abs(
                    position.alt_m - reference_position.alt_m
                )

                if (
                    horizontal_distance <= max_distance_m
                    and altitude_difference <= max_altitude_difference_m
                ):

                    comparable_records.append(record)

        # Analyse only spatially filtered measurements
        results = self.temporal_detector.analyse_all(
            comparable_records
        )

        return {
            "region_id": region_id,
            "zone_id": zone_id,
            "patrol_id": patrol_id,
            "hazard_type": hazard,
            "model_version": model_version,
            "total_measurements": len(records),
            "comparable_measurements": len(comparable_records),
            "excluded_measurements": (
                len(records) - len(comparable_records)
            ),
            "reference_observation_id": (
                reference["observation_id"]
                if reference is not None
                else None
            ),
            "max_distance_m": max_distance_m,
            "max_altitude_difference_m": max_altitude_difference_m,
            "viewpoint_verified": False,
            "analysis_status": "experimental",
            "measurement_unit": "image_coverage_percentage",
            "baseline_scope": "retained_measurement_window",
            "limitations": [
                "Camera viewpoint comparability is not verified",
                "Image coverage does not represent physical affected area",
                "Temporal results are not verified hazard progression"
            ],
            "analysis": results
        }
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

            # Calculate and store D2 image measurements
            if (
                self.images is not None
                and hasattr(self.detector, "supports_observation")
                and self.detector.supports_observation(observation)
            ):
                try:
                    image = load_observation_image(
                        observation,
                        self.images
                    )

                    measurements = measure_image_hazards(
                        image,
                        detections
                    )
                    supported_hazards = (
                        self.detector.supported_hazards
                        & {"fire", "smoke", "landslide", "structural_crack"}
                    )

                    # Record zero coverage for undetected hazards
                    for hazard in supported_hazards:
                        if hazard not in measurements:

                            features = {
                                "detection_count": 0,
                                "total_area_pixels": 0,
                                "coverage_percentage": 0.0
                            }

                            if hazard == "structural_crack":
                                features["region_count"] = 0
                            else:
                                features["confidence_scores"] = []
                                features["mean_confidence"] = None

                            measurements[hazard] = features

                    self.measurement_history.add(
                        observation,
                        measurements,
                        self.detector.version
                    )

                except Exception as exc:
                    if inference_errors is None:
                        raise

                    inference_errors.append({
                        "observation_id": observation.id,
                        "reason": f"D2 measurement failed: {exc}"
                    })
                else:

                    # Run D3 only after successful D2 measurement
                    if self.anomaly_detector is not None:

                        try:

                            anomaly_results = (
                                self.anomaly_detector.detect_all(
                                    measurements
                                )
                            )

                            # Identify both D1 and D3 model versions
                            model_version = (
                                f"{self.detector.version}|"
                                f"{self.anomaly_detector.version}"
                            )

                            self.anomaly_history.add(
                                observation,
                                anomaly_results,
                                model_version
                            )

                        except Exception as exc:

                            if inference_errors is None:
                                raise

                            inference_errors.append({
                                "observation_id": observation.id,
                                "reason": f"D3 anomaly detection failed: {exc}"
                            })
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
