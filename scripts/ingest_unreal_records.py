"""Forward Unreal sensor-record JSON files into the local AeroSentinel API."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import mimetypes
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

SENSORS = {
    "rgb": ("rgb", "camera"),
    "thermal": ("thermal", "thermal"),
    "waterlevel": ("water_level", "water_level"),
    "rainfall": ("rainfall", "rainfall"),
    "soilmoisture": ("soil_moisture", "soil_moisture"),
    "weather": ("weather", "weather"),
    "gas": ("gas", "gas"),
    "telemetry": ("telemetry", "telemetry"),
}
MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024


def _frame_path(record: dict[str, Any], record_path: Path) -> Path | None:
    frame_file = record.get("frame_file")
    if not isinstance(frame_file, str) or not frame_file:
        return None
    image_path = (record_path.parent / frame_file).resolve()
    if record_path.parent.resolve() not in image_path.parents:
        raise ValueError(f"{record_path}: frame_file must stay within the sensor directory")
    return image_path


def _readings(block: Any, sensor: str) -> dict[str, float]:
    if not isinstance(block, dict):
        return {}
    readings: dict[str, float] = {}
    for key, raw_value in block.items():
        if not isinstance(raw_value, (int, float)) or isinstance(raw_value, bool):
            continue
        value = float(raw_value)
        if not math.isfinite(value):
            continue
        if key.endswith("_measured"):
            name = key.removesuffix("_measured")
            if name.endswith("_cm"):
                name = name.removesuffix("_cm") + "_m"
                value /= 100.0
            readings[name] = value
        elif sensor == "telemetry":
            readings[key] = value
    return readings


def observation_from_record(
    record: dict[str, Any],
    record_path: Path,
    *,
    region_id: str = "region-001",
) -> dict[str, Any]:
    if record.get("schema") != "aero.sensor_record/1":
        raise ValueError(f"{record_path}: unsupported or missing Unreal sensor schema")
    sensor_name = re.sub(r"[^a-z]", "", str(record.get("sensor", "")).lower())
    sensor_info = SENSORS.get(sensor_name)
    if sensor_info is None:
        raise ValueError(f"{record_path}: unsupported sensor {record.get('sensor')!r}")
    sensor_type, block_name = sensor_info

    pose = record.get("pose")
    wgs84 = pose.get("wgs84") if isinstance(pose, dict) else None
    if not isinstance(wgs84, dict):
        raise ValueError(f"{record_path}: missing pose.wgs84")
    region = record.get("region")
    zone_name = region.get("region_id") if isinstance(region, dict) else None
    zone_slug = re.sub(r"[^a-z0-9]+", "-", str(zone_name or "unassigned").lower()).strip("-")
    run_id = str(record.get("scenario_run_id") or "unscoped")
    sample_index = record.get("sample_index")
    if not isinstance(sample_index, int) or isinstance(sample_index, bool) or sample_index < 0:
        raise ValueError(f"{record_path}: sample_index must be a non-negative integer")
    timestamp = record.get("utc_iso")
    if not isinstance(timestamp, str) or not timestamp:
        raise ValueError(f"{record_path}: missing utc_iso timestamp")
    sensor_block = record.get(block_name)

    digest = hashlib.sha256(f"{run_id}|{sensor_name}|{sample_index}".encode()).hexdigest()[:20]
    image_path = _frame_path(record, record_path)
    image_uri = image_path.as_uri() if image_path is not None else None

    return {
        "id": f"obs-{digest}",
        "region_id": region_id,
        "zone_id": f"{region_id}/z-{zone_slug}",
        "patrol_id": f"patrol-{run_id}",
        "sensor": sensor_type,
        "timestamp": timestamp,
        "position": {
            "lat": wgs84.get("latitude"),
            "lon": wgs84.get("longitude"),
            "alt_m": wgs84.get("altitude_m", 0.0),
        },
        "image_uri": image_uri,
        "readings": _readings(sensor_block, sensor_name),
    }


def _send_observation(api_url: str, observation: dict[str, Any], timeout: float) -> None:
    request = Request(
        f"{api_url.rstrip('/')}/observations",
        data=json.dumps([observation]).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read())
    if not isinstance(body, dict) or body.get("accepted") != 1 or body.get("rejected"):
        raise RuntimeError(f"API rejected Unreal record: {body!r}")


def _send_image(
    api_url: str,
    image_key: str,
    content: bytes,
    content_type: str,
    timeout: float,
) -> str:
    request = Request(
        f"{api_url.rstrip('/')}/media/{image_key}",
        data=content,
        headers={"Content-Type": content_type},
        method="PUT",
    )
    with urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read())
    expected_uri = f"/media/{image_key}"
    if not isinstance(body, dict) or body.get("image_uri") != expected_uri:
        raise RuntimeError(f"API did not confirm image upload: {body!r}")
    return f"{api_url.rstrip('/')}{expected_uri}"


def _load_state(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to read ingest state {path}: {exc}") from exc
    if not isinstance(data, dict) or any(not isinstance(key, str) or not isinstance(value, str)
                                         for key, value in data.items()):
        raise RuntimeError(f"Invalid ingest state file: {path}")
    return data


def _save_state(path: Path, state: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def ingest_once(
    data_root: Path,
    *,
    api_url: str,
    region_id: str,
    state_path: Path,
    timeout: float = 10.0,
) -> tuple[int, int]:
    root = data_root.resolve()
    if not root.is_dir():
        raise ValueError(f"Unreal dataset directory does not exist: {root}")
    state = _load_state(state_path)
    processed = 0
    deferred = 0
    for path in sorted(root.rglob("*.json")):
        relative = path.relative_to(root).as_posix()
        if "groundtruth" in (part.lower() for part in path.relative_to(root).parts):
            continue
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if state.get(relative) == digest:
            continue
        try:
            record = json.loads(content)
        except json.JSONDecodeError as exc:
            deferred += 1
            print(f"Waiting for complete Unreal record {relative}: {exc}", file=sys.stderr)
            continue
        if not isinstance(record, dict):
            raise ValueError(f"{path}: sensor record must be a JSON object")
        observation = observation_from_record(record, path, region_id=region_id)
        image_path = _frame_path(record, path)
        if image_path is not None:
            image_size = image_path.stat().st_size
            if image_size > MAX_IMAGE_SIZE_BYTES:
                raise ValueError(f"{image_path}: image exceeds the 10 MiB upload limit")
            content_type, _ = mimetypes.guess_type(image_path.name)
            if content_type not in {"image/jpeg", "image/png", "image/webp"}:
                raise ValueError(f"{image_path}: unsupported image format")
            image_key = f"{observation['id']}{image_path.suffix.lower()}"
            observation["image_uri"] = _send_image(
                api_url,
                image_key,
                image_path.read_bytes(),
                content_type,
                timeout,
            )
        _send_observation(api_url, observation, timeout)
        state[relative] = digest
        _save_state(state_path, state)
        processed += 1
    return processed, deferred


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    default_data_root = os.getenv("UNREAL_DATASET_ROOT")
    parser.add_argument(
        "--data",
        type=Path,
        default=default_data_root,
        required=default_data_root is None,
        help="Unreal Simulation/Datasets directory (or UNREAL_DATASET_ROOT)",
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--region-id", default="region-001")
    parser.add_argument("--state-file", type=Path)
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--watch", action="store_true", help="continue polling for new sensor records")
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()
    if args.poll_seconds <= 0 or args.timeout <= 0:
        parser.error("--poll-seconds and --timeout must be positive")
    state_path = args.state_file or args.data / ".aerosentinel-ingest-state"
    try:
        while True:
            processed, deferred = ingest_once(
                args.data,
                api_url=args.api_url,
                region_id=args.region_id,
                state_path=state_path,
                timeout=args.timeout,
            )
            print(f"Forwarded {processed} record(s); waiting on {deferred} incomplete record(s).")
            if not args.watch:
                break
            time.sleep(args.poll_seconds)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
