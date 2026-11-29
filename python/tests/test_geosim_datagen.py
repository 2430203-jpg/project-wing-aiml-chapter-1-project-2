from datetime import datetime, timedelta, timezone

from aerosentinel.autonomy.clock import SimClock
from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel.datagen.generator import generate_history
from aerosentinel.geosim.world import FireWorld, FloodWorld, GridZones
from aerosentinel_schemas import BoundingBox, GeoPoint, HazardType, Observation, SensorType

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
ORIGIN = GeoPoint(lat=22.5045, lon=88.3045)
ZONES = GridZones(
    "region-001",
    BoundingBox(south=22.5, west=88.3, north=22.509, east=88.309),
)


def test_flood_world_is_seeded_and_has_changing_environmental_features():
    sensors = [SensorType.RAINFALL, SensorType.SOIL_MOISTURE, SensorType.WATER_LEVEL, SensorType.WEATHER]
    first = FloodWorld(ZONES, ORIGIN, T0, seed=13)
    repeat = FloodWorld(ZONES, ORIGIN, T0, seed=13)
    later = T0 + timedelta(days=100)

    sample = first.sample(ORIGIN, T0, sensors)
    assert sample == repeat.sample(ORIGIN, T0, sensors)
    assert sample[SensorType.RAINFALL] != first.sample(ORIGIN, later, sensors)[SensorType.RAINFALL]
    assert sample[SensorType.WEATHER] != first.sample(ORIGIN, later, sensors)[SensorType.WEATHER]
    assert first.ground_truth(ORIGIN, T0 + timedelta(hours=1))[HazardType.FLOOD] > 0


def test_fire_world_exposes_spread_smoke_and_thermal_signals():
    world = FireWorld(ZONES, ORIGIN, T0, seed=19)
    sensors = [SensorType.THERMAL, SensorType.RGB, SensorType.WEATHER, SensorType.SOIL_MOISTURE]
    sample = world.sample(ORIGIN, T0, sensors)
    remote = GeoPoint(lat=22.53, lon=88.33)

    assert sample == FireWorld(ZONES, ORIGIN, T0, seed=19).sample(ORIGIN, T0, sensors)
    assert world.ground_truth(ORIGIN, T0)[HazardType.FIRE] > 0
    assert world.ground_truth(remote, T0) == {}
    assert sample[SensorType.THERMAL]["surface_temp_c"] > sample[SensorType.WEATHER]["temperature_c"] + 300
    assert sample[SensorType.RGB]["smoke_density"] > 50
    assert sample[SensorType.RGB]["fire_area_m2"] > 0

    drone = MockDrone(world, SimClock(T0), ORIGIN)
    observations = drone.capture(
        sensors,
        region_id="region-001",
        zone_id=world.zone_of(ORIGIN),
        patrol_id="fire-smoke-test",
    )
    assert all(isinstance(observation, Observation) for observation in observations)
    assert {observation.sensor for observation in observations} == set(sensors)


def test_history_is_reproducible_and_labels_both_hazards():
    zones = ["region-001/z-00", "region-001/z-01", "region-001/z-10"]
    observations, labels = generate_history("region-001", zones, ORIGIN, days=365, seed=7)
    repeated, repeated_labels = generate_history("region-001", zones, ORIGIN, days=365, seed=7)

    assert observations == repeated
    assert labels == repeated_labels
    assert all(isinstance(observation, Observation) for observation in observations)
    assert all(observation.model_dump(mode="json")["region_id"] == "region-001" for observation in observations)
    expected_sensors = {
        SensorType.RAINFALL,
        SensorType.SOIL_MOISTURE,
        SensorType.WATER_LEVEL,
        SensorType.WEATHER,
        SensorType.THERMAL,
        SensorType.RGB,
    }
    assert {observation.sensor for observation in observations} == expected_sensors
    rain = [observation.readings["rain_mm_h"] for observation in observations if observation.sensor is SensorType.RAINFALL]
    assert len(set(rain)) > 100
    assert any(label.flood for label in labels)
    assert any(label.fire for label in labels)
    assert all(label.timestamp.tzinfo is not None for label in labels)

    by_capture = {(item.zone_id, item.timestamp): {} for item in observations}
    for observation in observations:
        by_capture[(observation.zone_id, observation.timestamp)][observation.sensor] = observation.readings
    for label in labels:
        readings = by_capture[(label.zone_id, label.timestamp)]
        if label.flood:
            assert readings[SensorType.WATER_LEVEL]["water_level_m"] > 0.5
        if label.fire:
            thermal = readings[SensorType.THERMAL]["surface_temp_c"]
            ambient = readings[SensorType.WEATHER]["temperature_c"]
            assert thermal > ambient + 50
            assert readings[SensorType.RGB]["smoke_density"] > 30
