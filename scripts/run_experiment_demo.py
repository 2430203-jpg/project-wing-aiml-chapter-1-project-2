"""Exercise the local mission API and write a clearly labelled synthetic report."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path("runs/experiment-demo"))
    parser.add_argument("--seeds", type=int, default=2, choices=range(1, 11))
    args = parser.parse_args()
    api = args.api.rstrip("/") + "/experiments"

    def call(path: str, payload: dict | None = None, *, raw: bool = False):
        request = Request(api + path, data=json.dumps(payload).encode() if payload is not None else None,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=15) as response:
                data = response.read()
        except HTTPError as exc:
            raise RuntimeError(f"{path} returned {exc.code}: {exc.read().decode()}") from exc
        return data if raw else json.loads(data)

    def wait(path, finished):
        end = time.monotonic() + 90
        while time.monotonic() < end:
            row = call(path)
            if finished(row):
                return row
            time.sleep(0.25)
        raise TimeoutError(f"Timed out waiting for {path}")

    starters = {row["id"]: row for row in call("/starters")}
    scenario = starters["starter-outage"]
    scenario.update(id=f"demo-{uuid4().hex}", name="Demo river flood and sensor outage", duration_s=340, speed_multiplier=50)
    scenario["sensors"]["water_level"].update(outage_start_s=85, outage_end_s=135)
    saved = call("/scenarios", scenario)
    anchor = scenario["hazards"][0]["location"]
    plan = {"objective": "Measure a seeded flood and recover from water sensor dropout",
            "waypoints": [anchor], "automatic_investigation": True, "investigation_dwell_s": 12}
    run = call("/runs", {"scenario_id": saved["id"], "scenario_revision": saved["revision"], "plan": plan})
    root = f"/runs/{run['id']}"
    done = {"completed", "failed", "cancelled"}
    final = wait(root, lambda result: result["status"] in done)
    if final["status"] != "completed":
        raise RuntimeError(f"Mission finished as {final['status']}: {final['failure']}")
    early = call(root + "/replay?through_s=30")
    replay = call(root + "/replay")
    assert not any(event["kind"] == "incident" for event in early["events"])
    evidence = [event for event in replay["events"] if event["kind"] == "incident"]
    assert evidence and any(
        item["status"] == "stale" and item["sensor"] == "water_level"
        for event in replay["events"] if event["kind"] == "telemetry" for item in event["data"]["health"]
    )
    assert any(event["kind"] == "investigation" and event["data"]["outcome"] == "completed" for event in replay["events"])
    incident = evidence[0]["data"]["alert"]["id"]
    acknowledged = call(f"{root}/incidents/{incident}/acknowledge", {})
    assert acknowledged["alert"]["status"] == "acknowledged"

    evaluation = starters["starter-held-out"]
    evaluation.update(id=f"eval-{uuid4().hex}", duration_s=220)
    evaluation = call("/scenarios", evaluation)
    benchmark = call("/benchmarks", {
        "scenario_id": evaluation["id"], "scenario_revision": evaluation["revision"],
        "seeds": list(range(1001, 1001 + args.seeds)), "plans": [{"strategy": "fixed"}, {"strategy": "adaptive"}],
    })
    result = wait(f"/benchmarks/{benchmark['id']}",
                  lambda item: item["benchmark"]["status"] in {"completed", "failed"})
    if result["benchmark"]["status"] != "completed":
        raise RuntimeError(result["benchmark"]["failure"])

    args.output.mkdir(parents=True, exist_ok=True)
    for extension in ("html", "json"):
        (args.output / f"{run['id']}.{extension}").write_bytes(call(root + f"/report.{extension}", raw=True))
    (args.output / f"{benchmark['id']}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Synthetic mission {run['id']}, {len(evidence)} evidence updates, {len(result['benchmark']['results'])} benchmark runs")
    print(f"Reports written to {args.output.resolve()}")


if __name__ == "__main__":
    main()
