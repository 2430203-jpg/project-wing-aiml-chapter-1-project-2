from datetime import datetime, timedelta, timezone

from aerosentinel.api.app import create_app
from aerosentinel.storage.repository import InMemoryRepository
from aerosentinel_schemas import GeoPoint, Observation, SensorType
from fastapi.testclient import TestClient


def _observation(timestamp: datetime, *, water_depth: float) -> Observation:
    return Observation(
        id=f"obs-{timestamp.timestamp()}",
        region_id="region-001",
        zone_id="region-001/z-river",
        patrol_id="patrol-1",
        sensor=SensorType.WATER_LEVEL,
        timestamp=timestamp,
        position=GeoPoint(lat=22.5, lon=88.3),
        readings={
            "water_depth_m": water_depth,
            "soil_moisture_fraction": 0.9,
            "rainfall_mm_per_hour": 20.0,
        },
    )


def test_ingestion_generates_risk_and_alerts_for_dashboard():
    repository = InMemoryRepository()
    client = TestClient(create_app(repository))
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    rows = [
        _observation(start + timedelta(hours=index), water_depth=0.1 + index * 0.1)
        .model_dump(mode="json")
        for index in range(4)
    ]

    with client.websocket_connect("/ws/alerts?region_id=region-001") as websocket:
        response = client.post("/observations", json=rows)
        assert response.status_code == 200
        body = response.json()
        assert body["accepted"] == 4
        assert body["risk_scores"] == 1
        assert body["alerts"] >= 1
        live_alert = websocket.receive_json()

    assert live_alert["region_id"] == "region-001"
    assert client.get("/regions/region-001/risk").json()[0]["score"] > 0.7
    assert client.get("/regions/region-001/alerts").json()


def test_anomaly_endpoint_returns_timestamped_zone_events():
    repository = InMemoryRepository()
    start = datetime(2026, 11, 29, tzinfo=timezone.utc)
    repository.add_observations(
        [
            _observation(start + timedelta(minutes=index), water_depth=value)
            for index, value in enumerate([1.0, 1.0, 1.0, 1.0, 1.0, 10.0])
        ]
    )
    client = TestClient(create_app(repository))

    response = client.get("/regions/region-001/anomalies", params={"zone_id": "region-001/z-river"})

    assert response.status_code == 200
    assert all(event["zone_id"] == "region-001/z-river" for event in response.json())
    assert any(event["metric"] == "water_depth_m" for event in response.json())
