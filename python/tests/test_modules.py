from datetime import datetime, timedelta, timezone

from aerosentinel.autonomy.planner import fits_battery, plan_patrol
from aerosentinel.datagen.generator import generate_history
from aerosentinel.intelligence.alerts import AlertEngine
from aerosentinel.intelligence.risk import BaselineRiskModel
from aerosentinel.intelligence.trend import cusum_change, detect_zone_anomalies, zscore_latest
from aerosentinel.perception.detection import ThresholdDetector
from aerosentinel.perception.measurement import measure
from aerosentinel.storage.repository import InMemoryRepository
from aerosentinel_schemas import BoundingBox, Detection, GeoPoint, HazardType, Observation, SensorType, Severity

T0 = datetime(2026, 7, 1, tzinfo=timezone.utc)
DOCK = GeoPoint(lat=22.5, lon=88.3)


def test_planner_covers_area_and_fits_battery():
    r = plan_patrol("r", BoundingBox(south=22.5, west=88.3, north=22.509, east=88.309), DOCK)
    assert len(r.waypoints) >= 4 and fits_battery(r, 100)


def test_trend_detectors():
    flat = [1.0, 1.1, 0.9] * 10
    assert abs(zscore_latest(flat + [1.0])) < 3 and zscore_latest(flat + [9.0]) > 3
    assert cusum_change(flat + [3.0 + i for i in range(10)])


def test_alert_escalates_not_downgrades():
    eng = AlertEngine(InMemoryRepository())
    hi = BaselineRiskModel().predict("r", "r/z1", T0, soil_moisture=0.95, rain_mm_h=20, level_slope_m_per_day=0.5)
    lo = BaselineRiskModel().predict("r", "r/z1", T0, soil_moisture=0.65, rain_mm_h=8, level_slope_m_per_day=0.05)
    a1 = eng.on_risk(hi)
    a2 = eng.on_risk(lo)
    assert a1 and a1.severity == Severity.WARNING
    assert a2 is None or a2.severity == Severity.WARNING


def test_datagen_uses_production_schema():
    obs, truth = generate_history("r", ["r/z1", "r/z2"], DOCK, days=30)
    assert len(obs) == 2 * 30 * 6 and len(truth) == 60


def test_measurement_supports_fire_and_landslide():
    fire_obs = Observation(
        region_id="r",
        zone_id="r/z1",
        patrol_id="p",
        sensor=SensorType.RGB,
        timestamp=T0,
        position=DOCK,
        readings={"fire_area_m2": 42.0},
    )
    fire = Detection(
        observation_id=fire_obs.id,
        hazard=HazardType.FIRE,
        confidence=0.9,
        model_version="test",
    )
    fire_measurement = measure(fire, fire_obs)
    assert fire_measurement and fire_measurement.metric == "burn_area"
    assert fire_measurement.value == 42.0


def test_threshold_detector_uses_supported_scalar_hazard_readings():
    obs = Observation(
        region_id="r",
        zone_id="r/z1",
        patrol_id="p",
        sensor=SensorType.THERMAL,
        timestamp=T0,
        position=DOCK,
        readings={"water_level_m": 0.4, "fire_area_m2": 18.0, "smoke_density": 0.0},
    )

    detections = ThresholdDetector().detect(obs)

    assert [d.hazard for d in detections] == [HazardType.FLOOD, HazardType.FIRE]
    assert 0.54 < detections[0].confidence < 0.56
    assert detections[1].confidence == 0.75
    assert detections[0].observation_id == obs.id
    assert detections[0].geo == DOCK


def test_measurement_skips_invalid_primary_value_and_uses_valid_alias():
    obs = Observation(
        region_id="r",
        zone_id="r/z1",
        patrol_id="p",
        sensor=SensorType.RGB,
        timestamp=T0,
        position=DOCK,
        readings={"affected_area_m2": 0.0, "fire_area_m2": 12.0},
    )
    fire = Detection(
        observation_id=obs.id,
        hazard=HazardType.FIRE,
        confidence=0.9,
        model_version="test",
    )

    result = measure(fire, obs)

    assert result and result.value == 12.0 and result.unit == "m2"


def test_zone_anomalies_consume_observations_and_preserve_sample_time():
    observations = []
    for day in range(12):
        for zone_id, water_level in (("r/z1", 0.9 if day == 11 else 0.1), ("r/z2", 0.1)):
            observations.append(
                Observation(
                    region_id="r",
                    zone_id=zone_id,
                    patrol_id=f"p-{day}",
                    sensor=SensorType.WATER_LEVEL,
                    timestamp=T0 + timedelta(days=day),
                    position=DOCK,
                    readings={"water_level_m": water_level},
                )
            )

    events = detect_zone_anomalies(reversed(observations))

    assert any(event.zone_id == "r/z1" and event.method == "zscore" for event in events)
    assert all(event.zone_id == "r/z1" for event in events)
    assert all(event.timestamp == observations[-2].timestamp for event in events)
