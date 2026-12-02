from __future__ import annotations

import time
from datetime import timedelta

from aerosentinel.api.app import create_app
from aerosentinel.storage.experiments import ExperimentJournal
from aerosentinel.storage.repository import InMemoryRepository, SQLiteRepository
from aerosentinel_schemas import utcnow
from aerosentinel_schemas.experiments import CommandAcknowledgement, ExperimentRun, MissionCommand, RunStatus
from fastapi.testclient import TestClient


def wait_for(client, path, predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(path)
        assert response.is_success, response.text
        if predicate(result := response.json()):
            return result
        time.sleep(0.015)
    raise AssertionError(f"Timed out waiting for {path}: {result}")


def scenario(client, *, duration=45, evaluation=False, outage=False, speed=50, scenario_id=None):
    data = client.get("/experiments/starters").json()[0]
    data.update(duration_s=duration, speed_multiplier=speed, evaluation_only=evaluation)
    if scenario_id is not None:
        data["id"] = scenario_id
    data["hazards"][0].update(trigger_s=4, development_s=3, peak_s=34, recession_s=2)
    data["sensors"]["water_level"].update(
        interval_s=2, noise_sd=0, outage_start_s=12 if outage else None, outage_end_s=26 if outage else None,
    )
    response = client.post("/experiments/scenarios", json=data)
    assert response.status_code == 201, response.text
    return response.json()


def launch(client, scenario, **plan):
    response = client.post("/experiments/runs", json={
        "scenario_id": scenario["id"], "scenario_revision": scenario["revision"], "plan": plan,
    })
    assert response.status_code == 202, response.text
    return response.json()


def test_configured_run_records_cadence_dropout_evidence_and_replay(tmp_path, monkeypatch):
    monkeypatch.delenv("AEROSENTINEL_EXPERIMENT_DB_PATH", raising=False)
    repository = SQLiteRepository(tmp_path / "workflow.sqlite")
    with TestClient(create_app(repository)) as client:
        config = scenario(client, outage=True)
        route = [{"lat": 30.2245, "lon": 78.7845}]
        run = launch(client, config, waypoints=route)
        path = f"/experiments/runs/{run['id']}"
        wait_for(client, path, lambda row: row["status"] == "completed")
        before = client.get(f"{path}/replay", params={"through_s": 3}).json()
        assert not any(event["kind"] == "incident" for event in before["events"])
        assert all(item["available_sim_s"] <= 3 for item in before["observations"])
        after = client.get(f"{path}/replay").json()
        captures = [item for item in after["observations"] if item["observation"]["sensor"] == "water_level"]
        assert captures and all(item["run_id"] == run["id"] for item in captures)
        timestamps = [item["capture_sim_s"] for item in captures]
        assert timestamps == list(range(0, 12, 2)) + list(range(26, 47, 2))
        assert len({item["observation"]["timestamp"] for item in captures}) == len(captures)
        assert captures[0]["observation"]["readings"]["water_depth_m"] == 0
        assert captures[4]["observation"]["readings"]["water_depth_m"] > 1
        telemetry = {item["sim_s"]: item["data"] for item in after["events"] if item["kind"] == "telemetry"}
        stale = next(item for item in telemetry[22]["health"] if item["sensor"] == "water_level")
        resumed = next(item for item in telemetry[26]["health"] if item["sensor"] == "water_level")
        assert stale["status"] == "stale" and stale["missing"] > 0
        assert not telemetry[22]["forecast"]
        assert resumed["status"] == "good"
        incidents = [event["data"] for event in after["events"] if event["kind"] == "incident"]
        assert len(incidents) > 1 and len({item["alert"]["id"] for item in incidents}) == 1
        incident = incidents[0]["alert"]["id"]
        commands_before = client.get(f"{path}/commands").json()
        assert client.post(f"{path}/incidents/{incident}/acknowledge").json()["alert"]["status"] == "acknowledged"
        assert client.get(f"{path}/commands").json() == commands_before
        assert client.get(f"{path}/report.json").json()["metrics"]["truth_events"] == 1
        html = client.get(f"{path}/report.html")
        assert "Synthetic simulation experiment" in html.text and "<svg " in html.text
        edited = client.put(f"/experiments/scenarios/{config['id']}", json={**config, "seed": 999}).json()
        assert edited["revision"] == 2 and client.get(path).json()["scenario"]["seed"] == config["seed"]
    with TestClient(create_app(repository)) as client:
        assert client.get(path).json()["status"] == "completed"
    repository.close()


def test_duplicate_command_and_investigation_battery_rejection():
    with TestClient(create_app(InMemoryRepository())) as client:
        config = scenario(client, duration=100, speed=5)
        run = launch(client, config, initial_battery_pct=20.5, reserve_pct=20,
                     waypoints=[{"lat": 30.2245, "lon": 78.7845}])
        path = f"/experiments/runs/{run['id']}"
        wait_for(client, path, lambda item: item["status"] == "running")
        request = {"id": "manual-investigation", "run_id": run["id"], "drone_id": "DRN-001",
                   "action": "investigate", "target": {"lat": 30.2259, "lon": 78.7859}}
        assert client.post(f"{path}/commands", json=request).json()["state"] == "pending"
        assert client.post(f"{path}/commands", json=request).status_code == 202
        commands = wait_for(client, f"{path}/commands", lambda rows: any(row["state"] == "rejected" for row in rows))
        assert len([row for row in commands if row["command"]["id"] == request["id"]]) == 1
        assert "reserve" in next(row["reason"] for row in commands if row["state"] == "rejected")
        assert any(row["command"]["action"] == "return" and row["state"] == "applied" for row in commands)
        assert client.post(f"{path}/commands", json={**request, "action": "stop"}).status_code == 409
        wait_for(client, path, lambda row: row["status"] == "completed")


def test_restart_marks_orphaned_run_and_expired_command(tmp_path, monkeypatch):
    monkeypatch.delenv("AEROSENTINEL_EXPERIMENT_DB_PATH", raising=False)
    repository = SQLiteRepository(tmp_path / "restart.sqlite")
    with TestClient(create_app(repository)) as client:
        run = launch(client, scenario(client, duration=10))
        path = f"/experiments/runs/{run['id']}"
        ended = wait_for(client, path, lambda row: row["status"] == "completed")
    journal = ExperimentJournal(repository.database_path)
    orphan = ExperimentRun.model_validate(ended).model_copy(update={"status": RunStatus.RUNNING, "ended_at": None})
    now = utcnow()
    item = CommandAcknowledgement(
        command=MissionCommand(run_id=orphan.id, drone_id="DRN-001", action="stop"), state="pending",
        issued_at=now - timedelta(seconds=40), expires_at=now - timedelta(seconds=10), updated_at=now,
    )
    with journal.transaction():
        journal.put("run", orphan)
        journal.command(item)
    with TestClient(create_app(repository)) as client:
        assert client.get(path).json()["status"] == "failed"
        assert "restarted" in client.get(path).json()["failure"]
        assert client.get(f"{path}/commands").json()[-1]["state"] == "expired"
    journal.connection.close()
    repository.close()


def test_missing_checkpoints_and_held_out_comparison(monkeypatch):
    monkeypatch.delenv("AEROSENTINEL_LSTM_CHECKPOINT", raising=False)
    monkeypatch.delenv("AEROSENTINEL_YOLO_CHECKPOINT", raising=False)
    with TestClient(create_app(InMemoryRepository())) as client:
        item = scenario(client, duration=20, evaluation=True)
        base = {"scenario_id": item["id"], "scenario_revision": item["revision"]}
        for plan, key in (({"risk_model": "lstm"}, "AEROSENTINEL_LSTM_CHECKPOINT"),
                          ({"detector": "yolo"}, "AEROSENTINEL_YOLO_CHECKPOINT")):
            result = client.post("/experiments/runs", json={**base, "plan": plan})
            assert result.status_code == 422 and key in result.json()["detail"]
        assert client.get("/experiments/runs").json() == []
        second = scenario(client, duration=12, evaluation=True, scenario_id="second-evaluation")
        bench = client.post("/experiments/benchmarks", json={**base, "seeds": [1001, 1002],
                                                             "additional_scenarios": [{"id": second["id"], "revision": 1}],
                                                             "plans": [{}, {"strategy": "adaptive"}]})
        assert bench.status_code == 202, bench.text
        result = wait_for(client, f"/experiments/benchmarks/{bench.json()['id']}",
                          lambda row: row["benchmark"]["status"] in {"completed", "failed"})
        assert result["benchmark"]["status"] == "completed", result
        rows = result["benchmark"]["results"]
        assert len(rows) == 8 and len(result["variation"]) == 2
        assert [row["seed"] for row in rows] == [1001, 1002] * 4
        assert {row["scenario_id"] for row in rows} == {item["id"], second["id"]}
        assert all(row["truth_events"] == row["matched_events"] + row["missed_events"] for row in rows)
