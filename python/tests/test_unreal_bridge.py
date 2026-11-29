from __future__ import annotations

import json

from scripts.ingest_unreal_records import ingest_once, observation_from_record


def _record(*, sensor: str = "WaterLevel", run_id: str = "run-1") -> dict:
    return {
        "schema": "aero.sensor_record/1",
        "sensor": sensor,
        "scenario_run_id": run_id,
        "sample_index": 12,
        "utc_iso": "2026-11-29T01:00:00Z",
        "pose": {"wgs84": {"latitude": 22.5, "longitude": 88.3, "altitude_m": 40}},
        "region": {"region_id": "River Floodplain"},
        "water_level": {"water_depth_cm_measured": 125.0, "water_depth_cm_ground_truth": 200.0},
    }


def test_record_conversion_uses_measurements_not_ground_truth(tmp_path):
    observation = observation_from_record(_record(), tmp_path / "record.json")

    assert observation["sensor"] == "water_level"
    assert observation["zone_id"] == "region-001/z-river-floodplain"
    assert observation["readings"] == {"water_depth_m": 1.25}
    assert observation["id"] == observation_from_record(_record(), tmp_path / "other.json")["id"]


def test_ingest_once_forwards_records_and_remembers_file_hashes(tmp_path, monkeypatch):
    from scripts import ingest_unreal_records as bridge

    data = tmp_path / "datasets"
    record_path = data / "WaterLevel" / "DRN-001" / "run-1" / "sample.json"
    record_path.parent.mkdir(parents=True)
    record_path.write_text(json.dumps(_record()), encoding="utf-8")
    calls = []
    monkeypatch.setattr(bridge, "_send_observation", lambda *args: calls.append(args[1]))
    state_path = tmp_path / "state"

    assert ingest_once(data, api_url="http://localhost", region_id="r", state_path=state_path) == (1, 0)
    assert ingest_once(data, api_url="http://localhost", region_id="r", state_path=state_path) == (0, 0)
    assert len(calls) == 1
    assert json.loads(state_path.read_text(encoding="utf-8"))


def test_ingest_once_uploads_frame_before_forwarding_observation(tmp_path, monkeypatch):
    from scripts import ingest_unreal_records as bridge

    data = tmp_path / "datasets"
    record_path = data / "RGB" / "DRN-001" / "run-1" / "sample.json"
    record_path.parent.mkdir(parents=True)
    record = _record(sensor="RGB")
    record["frame_file"] = "frame.png"
    record_path.write_text(json.dumps(record), encoding="utf-8")
    frame = b"\x89PNG\r\n\x1a\nframe"
    (record_path.parent / "frame.png").write_bytes(frame)
    state_path = tmp_path / "state"
    uploaded = []
    forwarded = []

    def send_image(api_url, image_key, content, content_type, timeout):
        uploaded.append((image_key, content, content_type))
        return f"{api_url}/media/{image_key}"

    monkeypatch.setattr(bridge, "_send_image", send_image)
    monkeypatch.setattr(bridge, "_send_observation", lambda _, row, __: forwarded.append(row))

    assert bridge.ingest_once(
        data,
        api_url="http://localhost:8000",
        region_id="r",
        state_path=state_path,
    ) == (1, 0)
    assert uploaded == [("obs-" + bridge.hashlib.sha256(b"run-1|rgb|12").hexdigest()[:20] + ".png", frame, "image/png")]
    assert forwarded[0]["image_uri"] == f"http://localhost:8000/media/{uploaded[0][0]}"
