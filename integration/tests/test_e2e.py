"""E2: end-to-end smoke test on every merge.
dock -> patrol (MockDrone in 2D geo-sim) -> ingest -> detect -> measure -> investigate -> alert -> API.
The same DroneInterface boundary is used by the Unreal adapter for 3D integration."""
import json
from datetime import datetime, timedelta, timezone

from aerosentinel.api.app import create_app
from aerosentinel.autonomy.clock import SimClock
from aerosentinel.autonomy.dock import DockSimulator
from aerosentinel.autonomy.investigation import InvestigationController
from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel.autonomy.scheduler import MissionScheduler
from aerosentinel.geosim.world import FloodWorld, GridZones
from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.intelligence.alerts import AlertEngine
from aerosentinel.perception.detection import ThresholdDetector
from aerosentinel.perception.measurement import measure
from aerosentinel.storage.repository import InMemoryRepository, SQLiteRepository
from aerosentinel_schemas import BoundingBox, GeoPoint, HazardType, Observation, SensorType, Severity, new_id
from fastapi.testclient import TestClient

T0 = datetime(2026, 7, 1, tzinfo=timezone.utc)
DOCK = GeoPoint(lat=22.5000, lon=88.3000)
AREA = BoundingBox(south=22.5000, west=88.3000, north=22.5090, east=88.3090)   # ~1 km square


def build():
    clock = SimClock(T0)
    zones = GridZones("region-001", AREA)
    world = FloodWorld(zones, flood_center=GeoPoint(lat=22.5045, lon=88.3045), start=T0 - timedelta(hours=2))
    drone = MockDrone(world, clock, DOCK)
    repo = InMemoryRepository()
    sched = MissionScheduler(drone, clock, DockSimulator(), zones, DOCK, sink=repo.add_observations)
    return clock, zones, drone, repo, sched


def test_full_pipeline_raises_verified_flood_alert():
    clock, zones, drone, repo, sched = build()

    result = sched.run_patrol()
    assert result.observations and drone.battery_level() == 100.0       # recharged after landing
    assert drone.get_state().mode == "docked"

    # round-trip through ingestion validation as the API/ingest path would see it
    assert ingest_observations([o.model_dump(mode="json") for o in result.observations],
                               InMemoryRepository()).rejected == []

    detector, engine = ThresholdDetector(), AlertEngine(repo)
    flagged = [(o, d) for o in result.observations for d in detector.detect(o)]
    assert flagged, "flood should be visible to the patrol"
    obs, det = max(flagged, key=lambda p: p[1].confidence)

    def verifier(evidence):
        hits = [d for o in evidence for d in detector.detect(o)]
        return (len(hits) >= 2, max((d.confidence for d in hits), default=0.0), HazardType.FLOOD)

    verdict = InvestigationController(drone, verifier).investigate(new_id("anom"), obs.position, obs.region_id, obs.zone_id)
    assert verdict.verified

    alert = engine.on_detection(det, obs.region_id, obs.zone_id, verified=verdict.verified, measurement=measure(det, obs))
    again = engine.on_detection(det, obs.region_id, obs.zone_id, verified=True, measurement=measure(det, obs))
    assert again.id == alert.id, "duplicate alerts must be merged"
    assert len(repo.alerts("region-001")) == 1

    client = TestClient(create_app(repo))
    body = client.get("/regions/region-001/alerts").json()
    assert body[0]["hazard"] == "flood" and body[0]["severity"] in {s.value for s in Severity}


def test_api_accepts_observations_and_returns_history():
    clock, zones, drone, repo, sched = build()
    result = sched.run_patrol()
    client = TestClient(create_app(repo))

    body = client.post(
        "/observations",
        json=[o.model_dump(mode="json") for o in result.observations],
    ).json()
    assert body["accepted"] == len(result.observations)
    assert body["rejected"] == []

    history = client.get(
        "/regions/region-001/observations",
        params={"zone_id": result.observations[0].zone_id},
    )
    assert history.status_code == 200
    assert history.json()


def test_live_api_ingest_ws_acknowledge_anomalies_and_notifications(tmp_path, monkeypatch):
    jsonl_path = tmp_path / "alerts.jsonl"
    monkeypatch.delenv("OBJECT_STORE_URL", raising=False)
    monkeypatch.setenv("AEROSENTINEL_API_KEY", "e2e-secret")
    monkeypatch.setenv("AEROSENTINEL_MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("AEROSENTINEL_DLQ_PATH", str(tmp_path / "dlq.sqlite3"))
    monkeypatch.setenv("AEROSENTINEL_EXPERIMENT_DB_PATH", str(tmp_path / "experiments.sqlite3"))
    monkeypatch.setenv("AEROSENTINEL_ALERT_JSONL_PATH", str(jsonl_path))

    repo = SQLiteRepository(tmp_path / "repo.sqlite3")
    headers = {"X-API-Key": "e2e-secret"}
    zone_id = "region-001/z-11"
    pos = GeoPoint(lat=22.5045, lon=88.3045, alt_m=40.0)
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"

    try:
        with TestClient(create_app(repo)) as client:
            assert client.get("/regions").status_code == 401
            assert client.get("/health").status_code == 200

            upload = client.put(
                "/media/patrol-frame.png",
                content=png_bytes,
                headers={**headers, "Content-Type": "image/png"},
            )
            assert upload.status_code == 200
            assert upload.json()["image_uri"] == "/media/patrol-frame.png"
            assert client.get("/media/patrol-frame.png").status_code == 401
            assert client.get("/media/patrol-frame.png", headers=headers).content == png_bytes

            rows: list[dict] = []
            levels = [0.1, 0.1, 0.1, 0.1, 0.1, 0.9, 1.8]
            for idx, depth in enumerate(levels):
                ts = T0 + timedelta(hours=idx)
                rows.append(
                    Observation(
                        region_id="region-001",
                        zone_id=zone_id,
                        patrol_id="patrol-e2e",
                        sensor=SensorType.WATER_LEVEL,
                        timestamp=ts,
                        position=pos,
                        readings={"water_level_m": depth},
                    ).model_dump(mode="json")
                )
            rows.append(
                Observation(
                    region_id="region-001",
                    zone_id=zone_id,
                    patrol_id="patrol-e2e",
                    sensor=SensorType.SOIL_MOISTURE,
                    timestamp=T0 + timedelta(hours=len(levels) - 1),
                    position=pos,
                    readings={"soil_moisture": 0.95},
                ).model_dump(mode="json")
            )
            rows.append(
                Observation(
                    region_id="region-001",
                    zone_id=zone_id,
                    patrol_id="patrol-e2e",
                    sensor=SensorType.RAINFALL,
                    timestamp=T0 + timedelta(hours=len(levels) - 1),
                    position=pos,
                    readings={"rain_mm_h": 24.0},
                ).model_dump(mode="json")
            )
            rows.append({"bad": "row"})

            with client.websocket_connect("/ws/alerts?region_id=region-001&api_key=e2e-secret") as ws:
                ingest = client.post("/observations", json=rows, headers=headers)
                assert ingest.status_code == 200, ingest.text
                summary = ingest.json()
                assert summary["accepted"] == len(rows) - 1
                assert summary["deferred"] == 0
                assert len(summary["rejected"]) == 1
                assert summary["risk_scores"] >= 1
                assert summary["alerts"] >= 1

                pushed = ws.receive_json()
                assert pushed["region_id"] == "region-001"
                assert pushed["zone_id"] == zone_id
                assert pushed["severity"] in {Severity.WARNING.value, Severity.CRITICAL.value}

                ack = client.post(
                    f"/alerts/{pushed['id']}/acknowledge",
                    params={"region_id": "region-001"},
                    headers=headers,
                )
                assert ack.status_code == 200
                assert ack.json()["status"] == "acknowledged"
                assert ws.receive_json()["status"] == "acknowledged"

            assert client.app.state.dead_letters.counts() == {"quarantined": 1}

            risks = client.get("/regions/region-001/risk", headers=headers).json()
            assert risks and risks[0]["score"] >= 0.7

            anomalies = client.get("/regions/region-001/anomalies", headers=headers).json()
            assert anomalies and any(item["method"] in {"zscore", "cusum"} for item in anomalies)

            img_anomalies = client.get("/regions/region-001/image-anomalies", headers=headers)
            assert img_anomalies.status_code == 200
            assert img_anomalies.json() == []

            events = [json.loads(line) for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line]
            assert events and events[0]["event"] in {"created", "escalated"}
            assert events[0]["alert"]["id"] == pushed["id"]
    finally:
        repo.close()
