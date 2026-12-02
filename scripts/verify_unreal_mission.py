"""Exercise a connected L_AeroValley session through the same HTTP API used by the dashboard."""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

TERMINAL = {"failed", "cancelled", "completed"}


def require(value: bool, message: str) -> None:
    if not value:
        raise RuntimeError(message)


class ValleyCheck:
    def __init__(self, api: str, timeout: float) -> None:
        self.api = api.rstrip("/")
        self.timeout = timeout
        self.run_id = f"valley-{uuid4().hex[:12]}"
        self.run_url = f"/experiments/runs/{self.run_id}"
        self.drone_id = ""

    def call(self, path: str, data: dict | None = None, *, binary: bool = False):
        request = Request(self.api + path, data=json.dumps(data).encode() if data is not None else None,
                          headers={"Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=20) as response:
                raw = response.read()
        except HTTPError as exc:
            raise RuntimeError(f"{path} returned {exc.code}: {exc.read().decode()}") from exc
        return raw if binary else json.loads(raw)

    def wait(self, description: str, read, condition):
        until = time.monotonic() + self.timeout
        while time.monotonic() < until:
            data = read()
            if condition(data):
                return data
            if isinstance(data, dict):
                run = data.get("run", data)
                require(run.get("status") not in TERMINAL,
                        f"Run ended while waiting for {description}: {run.get('status')} {run.get('failure')}")
            time.sleep(0.2)
        raise TimeoutError(f"Timed out waiting for {description} in {self.run_id}")

    def command(self, action: str, **params) -> None:
        key = f"{action}-{self.run_id}"
        payload = dict(id=key, action=action, run_id=self.run_id, drone_id=self.drone_id, ttl_s=60, **params)
        path = self.run_url + "/commands"
        self.call(path, payload)
        ack = self.wait(key, lambda: next(row for row in self.call(path) if row["command"]["id"] == key),
                        lambda row: row["state"] in {"applied", "rejected", "expired", "failed"})
        require(ack["state"] == "applied", f"{key}: {ack['state']} ({ack['reason']})")
        retry = self.call(path, payload)
        require(ack == retry, f"Retry changed the applied acknowledgement of {key}")
        print(f"  {action}: {ack['reason']}", flush=True)

    def fly(self, *, require_frames: bool, speed: int = 2) -> dict:
        capabilities = self.call("/experiments/capabilities")["unreal"]
        require(capabilities.get("state") == "ready", f"Unreal bridge unavailable: {capabilities.get('reason')}")
        require("L_AeroValley" in capabilities.get("level", ""), f"Expected L_AeroValley. Bridge: {capabilities}")
        home = capabilities["home"]
        self.drone_id = capabilities.get("drone_id") or "DRN-001"
        lat, lon = home["lat"], home["lon"]
        north_m, east_m = 1 / 111320, 1 / (111320 * math.cos(math.radians(lat)))

        def point(north: float, east: float):
            return {"lat": lat + north * north_m, "lon": lon + east * east_m}

        scenario = self.call("/experiments/scenarios", {
            "id": f"scenario-{self.run_id}", "name": f"L_AeroValley flight check {self.run_id}",
            "description": "Synthetic native flood, water outage and operator investigation near the active dock.",
            "seed": 42, "region_id": "aero-valley", "duration_s": 100, "speed_multiplier": speed,
            "bounds": {"south": lat - 60*north_m, "north": lat + 60*north_m,
                       "west": lon - 60*east_m, "east": lon + 60*east_m},
            "hazards": [{"kind": "flood", "location": point(0, 0), "trigger_s": 1,
                         "development_s": 2, "peak_s": 65, "recession_s": 12, "radius_m": 90, "peak_depth_m": 1.2}],
            "sensors": {"water_level": {"interval_s": 1, "noise_sd": 0.03, "outage_start_s": 6, "outage_end_s": 10},
                        "rgb": {"interval_s": 3}, "thermal": {"interval_s": 4}},
        })
        plan = {"drone_id": self.drone_id, "objective": "Verify native bridge command receipts and flight replay",
                "waypoints": [point(18, 4), point(4, 18)], "altitude_agl_m": 12,
                "speed_mps": min(3, capabilities.get("max_speed_mps", 3)), "investigation_dwell_s": 30}
        queued = self.call("/experiments/runs", {"id": self.run_id, "scenario_id": scenario["id"],
                           "scenario_revision": scenario["revision"], "simulator": "unreal", "plan": plan})
        require(queued["simulator"] == "unreal", "Run was not assigned to Unreal")
        print(f"Saved {scenario['id']} and launched native flight {self.run_id}.", flush=True)
        try:
            self.wait("start and first flight movement", lambda: self.call(self.run_url + "/telemetry"),
                      lambda snap: snap["run"]["status"] == "running" and snap["connected"] and not snap["stale"]
                      and snap["telemetry"] and snap["telemetry"]["data"]["distance_m"] >= 2)
            self.command("investigate", target=point(18, 10))
            self.command("resume")
            self.wait("water sensor recovery", lambda: self.call(self.run_url + "/telemetry"),
                      lambda snap: snap["run"]["sim_s"] >= 11 and snap["telemetry"] and any(
                          item["sensor"] == "water_level" and item["status"] == "good" and item["dropout"] >= 4
                          for item in snap["telemetry"]["data"]["health"]))
            self.command("return")
            final = self.wait("docking", lambda: self.call(self.run_url), lambda run: run["status"] in TERMINAL)
            require(final["status"] == "completed", f"Native mission ended with {final['status']}: {final['failure']}")
        except BaseException:
            current = self.call(self.run_url)
            if current["status"] not in TERMINAL:
                self.call(self.run_url + "/commands", {"id": f"cleanup-{self.run_id}", "action": "stop",
                          "run_id": self.run_id, "drone_id": self.drone_id, "ttl_s": 60})
            raise

        commands = self.call(self.run_url + "/commands")
        replay = self.call(self.run_url + "/replay")
        early = self.call(self.run_url + "/replay?through_s=2")
        require(all(row["available_sim_s"] <= 2 for row in early["observations"]) and
                all(event["sim_s"] <= 2 for event in early["events"]), "Replay returned data from after the cutoff")
        require(self.call(self.run_url + "/commands") == commands and self.call(self.run_url + "/replay") == replay,
                "Read-only replay changed the completed flight")
        require(all(any(row["state"] == "applied" and row["command"]["action"] == action for row in commands)
                    for action in ("start", "investigate", "resume", "return")), "Missing native command outcome")
        for row in commands:
            key = row["command"]["id"]
            updates = [event["data"]["state"] for event in replay["events"] if event["kind"] == "command"
                       and event["data"]["command"]["id"] == key]
            require(updates == ["pending", "accepted", "applied"], f"Unexpected transitions for {key}: {updates}")
        flight = [event for event in replay["events"] if event["kind"] == "telemetry"]
        require(len(flight) > 1 and all(p["data"]["source"] == "unreal" for p in flight), "Missing native flight path")
        sessions = {p["data"]["bridge_session"] for p in flight}
        steps = [p["data"]["bridge_step"] for p in flight]
        require(len(sessions) == 1 and all(sessions) and sorted(set(steps)) == steps,
                "Flight poses do not carry one ordered native bridge session")
        require(any(event["kind"] == "native_configuration" and event["data"]["level"] == capabilities["level"]
                    for event in replay["events"]), "Missing native scenario configuration acknowledgement")
        require(any(p["data"]["altitude_above_home_m"] > 1 for p in flight), "Flight stayed at dock height")
        step_sizes = [pose["data"]["bridge_step_duration_s"] for pose in flight if pose["data"]["bridge_step"] > 0]
        require(min(step_sizes) + 1e-5 >= .05 * speed and max(step_sizes) <= min(.5, .25 * speed) + 1e-5,
                f"Native step durations outside the {speed}x frame policy: {min(step_sizes)}–{max(step_sizes)} s")
        exports = [event["data"] for event in replay["events"] if event["kind"] == "native_export"]
        require(len(exports) == 1 and not exports[0]["missing_at_close"] and exports[0]["capture_counts"],
                f"Native capture drain did not confirm every registered sensor sample: {exports}")
        require(any(item["sensor"] == "water_level" and item["status"] == "stale"
                    for p in flight for item in p["data"]["health"]), "Recorded health never showed the water outage")
        water = [r for r in replay["observations"] if r["observation"]["sensor"] == "water_level"]
        dropped = sorted(round(r["capture_sim_s"], 3) for r in water if not r["observation"]["readings"])
        # Sensors sample the first physics slice crossing each due time; variable-size steps can add up to 50 ms.
        require(len(dropped) == 4 and all(abs(actual - due) <= 0.051 for actual, due in zip(dropped, range(6, 10))),
                f"Unexpected water dropout interval: {dropped}")
        require(all(row["run_id"] == self.run_id and row["observation"]["patrol_id"] == self.run_id
                    for row in replay["observations"]), "A capture was attributed to another run")
        frames = {}
        for row in replay["observations"]:
            obs = row["observation"]
            if obs["image_uri"]:
                frames.setdefault(obs["sensor"], []).append(obs["image_uri"])
        for kind, uris in frames.items():
            for uri in uris:
                require(self.call(uri, binary=True).startswith(b"\x89PNG\r\n\x1a\n"), f"Missing native {kind} PNG {uri}")
        if require_frames:
            require(all(frames.get(sensor) for sensor in ("rgb", "thermal")), "Missing RGB or false-colour camera frame")
        evidence = [event for event in replay["events"] if event["kind"] == "incident"]
        require(evidence, "Configured flood produced no measured incident evidence")
        return {"run_id": self.run_id, "level": capabilities["level"], "status": final["status"],
                "session": next(iter(sessions)), "sim_s": final["sim_s"], "distance_m": flight[-1]["data"]["distance_m"],
                "speed_multiplier": speed, "acknowledged_step_range_s": [min(step_sizes), max(step_sizes)],
                "max_above_home_m": max(p["data"]["altitude_above_home_m"] for p in flight),
                "final_above_home_m": flight[-1]["data"]["altitude_above_home_m"],
                "initial_battery_pct": flight[0]["data"]["battery_pct"], "final_battery_pct": flight[-1]["data"]["battery_pct"],
                "native_export": exports[0],
                "poses": len(flight), "captures": len(replay["observations"]), "water_dropout_s": dropped,
                "frames": {key: len(value) for key, value in frames.items()}, "incident_updates": len(evidence),
                "commands": [{"action": row["command"]["action"], "reason": row["reason"]} for row in commands]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8000", help="API origin (or Vite origin followed by /api)")
    parser.add_argument("--timeout", type=float, default=120, help="Wall seconds allowed per native transition")
    parser.add_argument("--speed", type=int, choices=[1, 2], default=2, help="Simulation seconds per wall second")
    parser.add_argument("--require-frames", action="store_true", help="Require rendered RGB and false-colour PNGs")
    parser.add_argument("--output", type=Path, help="Save the verification summary as JSON")
    args = parser.parse_args()
    summary = ValleyCheck(args.api, args.timeout).fly(require_frames=args.require_frames, speed=args.speed)
    text = json.dumps(summary, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf8")
    print(text)


if __name__ == "__main__":
    main()
