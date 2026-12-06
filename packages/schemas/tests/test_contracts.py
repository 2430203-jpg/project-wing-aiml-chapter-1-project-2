from datetime import datetime, timezone
from math import inf, nan

import pytest
from aerosentinel_schemas import (
    BoundingBox,
    GeoPoint,
    Observation,
    SensorType,
)
from aerosentinel_schemas.geo import haversine_m, offset
from pydantic import ValidationError


def test_naive_timestamp_rejected():
    with pytest.raises(ValidationError):
        Observation(
            region_id="r",
            zone_id="r/z1",
            patrol_id="p",
            sensor=SensorType.RGB,
            timestamp=datetime(2026, 1, 1),
            position=GeoPoint(lat=0, lon=0),
        )


def test_extra_fields_forbidden_and_frozen():
    obs = Observation(
        region_id="r",
        zone_id="r/z1",
        patrol_id="p",
        sensor=SensorType.RGB,
        timestamp=datetime.now(timezone.utc),
        position=GeoPoint(lat=0, lon=0),
    )
    with pytest.raises(ValidationError):
        obs.region_id = "other"
    with pytest.raises(ValidationError):
        Observation.model_validate({**obs.model_dump(), "surprise": 1})


def test_roundtrip_json():
    obs = Observation(
        region_id="r",
        zone_id="r/z1",
        patrol_id="p",
        sensor=SensorType.WATER_LEVEL,
        timestamp=datetime.now(timezone.utc),
        position=GeoPoint(lat=22.5, lon=88.3),
        readings={"water_level_m": 1.2},
    )
    assert Observation.model_validate_json(obs.model_dump_json()) == obs


def test_offset_and_haversine_agree():
    a = GeoPoint(lat=22.5, lon=88.3)
    assert haversine_m(a, offset(a, north_m=300, east_m=400)) == pytest.approx(
        500, rel=1e-3
    )


@pytest.mark.parametrize("altitude", [inf, -inf, nan])
def test_geopoint_rejects_non_finite_altitude(altitude):
    with pytest.raises(ValidationError):
        GeoPoint(lat=0, lon=0, alt_m=altitude)


@pytest.mark.parametrize(
    "bounds",
    [
        {"south": 10, "west": 20, "north": 5, "east": 25},
        {"south": 10, "west": 20, "north": 10, "east": 25},
        {"south": 10, "west": 25, "north": 15, "east": 20},
        {"south": 10, "west": 20, "north": 15, "east": 20},
    ],
)
def test_bounding_box_rejects_invalid_order(bounds):
    with pytest.raises(ValidationError):
        BoundingBox(**bounds)
