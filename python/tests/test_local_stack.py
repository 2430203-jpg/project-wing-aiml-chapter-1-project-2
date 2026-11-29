from datetime import datetime, timedelta, timezone

from aerosentinel.api.app import create_app
from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.storage.repository import InMemoryRepository, SQLiteRepository
from aerosentinel_schemas import (
    Alert,
    AlertStatus,
    GeoPoint,
    HazardType,
    Observation,
    RiskScore,
    SensorType,
    Severity,
)
from fastapi.testclient import TestClient

T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


def observation(region: str = "r1", zone: str = "r1/z1", *, offset: int = 0) -> Observation:
    return Observation(
        id=f"obs-{region}-{offset}",
        region_id=region,
        zone_id=zone,
        patrol_id="patrol-1",
        sensor=SensorType.WATER_LEVEL,
        timestamp=T0 + timedelta(minutes=offset),
        position=GeoPoint(lat=22.5, lon=88.3),
        readings={"water_level_m": float(offset)},
    )


def risk(region: str = "r1", zone: str = "r1/z1", *, offset: int = 0) -> RiskScore:
    return RiskScore(
        region_id=region,
        zone_id=zone,
        hazard=HazardType.FLOOD,
        score=0.5 + offset / 10,
        horizon_hours=24,
        model_version="test",
        timestamp=T0 + timedelta(minutes=offset),
    )


def alert(region: str = "r1", zone: str = "r1/z1") -> Alert:
    return Alert(
        dedupe_key=f"{zone}:flood",
        region_id=region,
        zone_id=zone,
        hazard=HazardType.FLOOD,
        severity=Severity.WARNING,
        created_at=T0,
        updated_at=T0,
    )


def test_sqlite_repository_persists_idempotent_observations_and_latest_risk(tmp_path):
    database = tmp_path / "simulation.sqlite3"
    repo = SQLiteRepository(database)
    original = observation(offset=1)
    persisted_alert = alert()
    repo.add_observations([original, observation(offset=2)])
    repo.add_observations([original.model_copy(update={"readings": {"water_level_m": 9.0}})])
    repo.add_risk(risk(offset=1))
    repo.add_risk(risk(offset=2))
    repo.upsert_alert(persisted_alert)
    repo.close()

    reopened = SQLiteRepository(database)
    try:
        rows = reopened.observations_for_region("r1", limit=1)
        assert len(rows) == 1 and rows[0].timestamp == T0 + timedelta(minutes=2)
        assert len(reopened.observations("r1/z1")) == 2
        assert reopened.observations("r1/z1")[0].readings == {"water_level_m": 9.0}
        assert reopened.latest_risk("r1") == [risk(offset=2)]
        assert reopened.regions() == ["r1"]
        assert reopened.zones("r1") == ["r1/z1"]
        assert reopened.alerts("r1") == [persisted_alert]
        assert reopened.open_alert_by_key("r1/z1:flood") == persisted_alert
        resolved = persisted_alert.model_copy(update={"status": AlertStatus.RESOLVED})
        reopened.upsert_alert(resolved)
        assert reopened.open_alert_by_key("r1/z1:flood") is None
    finally:
        reopened.close()


def test_ingestion_rejects_bad_rows_without_losing_valid_rows():
    repo = InMemoryRepository()
    valid = observation()
    report = ingest_observations(
        [valid.model_dump(mode="json"), {"region_id": "missing-fields"}, None],
        repo,
    )

    assert report.accepted == 1
    assert [item["index"] for item in report.rejected] == [1, 2]
    assert repo.observations("r1/z1") == [valid]


def test_api_region_queries_are_scoped_and_filtered():
    repo = InMemoryRepository()
    repo.add_observations([observation(), observation("r2", "r2/z1")])
    repo.add_risk(risk())
    repo.add_risk(risk(offset=2))
    repo.upsert_alert(alert())
    client = TestClient(create_app(repo))

    assert client.get("/regions").json() == ["r1", "r2"]
    assert client.get("/regions/r1").json() == {"region_id": "r1", "zones": ["r1/z1"]}
    assert client.get("/regions/r1/observations").json()[0]["region_id"] == "r1"
    assert len(client.get("/regions/r1/observations", params={"limit": 1}).json()) == 1
    latest = client.get("/regions/r1/risk", params={"hazard": "flood"}).json()
    assert len(latest) == 1 and latest[0]["score"] == 0.7
    assert len(client.get("/regions/r1/alerts", params={"status": "open"}).json()) == 1
    assert client.get("/regions/unknown").status_code == 404
    assert client.get("/regions/r1/observations", params={"limit": 0}).status_code == 422


def test_api_ingest_rejection_payload_and_acknowledgement_websocket():
    repo = InMemoryRepository()
    existing = alert()
    client = TestClient(create_app(repo))
    body = client.post(
        "/observations",
        json=[observation().model_dump(mode="json"), {"region_id": "invalid"}, None],
    ).json()
    assert body["accepted"] == 1
    assert [item["index"] for item in body["rejected"]] == [1, 2]

    with client.websocket_connect("/ws/alerts?region_id=r1") as websocket:
        published = client.post("/alerts", json=existing.model_dump(mode="json"))
        assert published.status_code == 200
        assert websocket.receive_json()["id"] == existing.id
        response = client.post(
            f"/alerts/{existing.id}/acknowledge",
            params={"region_id": "r1"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == AlertStatus.ACKNOWLEDGED.value
        assert websocket.receive_json()["status"] == AlertStatus.ACKNOWLEDGED.value
    assert repo.alerts("r1")[0].status == AlertStatus.ACKNOWLEDGED
    resolved = existing.model_copy(update={"status": AlertStatus.RESOLVED})
    repo.upsert_alert(resolved)
    assert client.post(
        f"/alerts/{existing.id}/acknowledge",
        params={"region_id": "r1"},
    ).status_code == 409
