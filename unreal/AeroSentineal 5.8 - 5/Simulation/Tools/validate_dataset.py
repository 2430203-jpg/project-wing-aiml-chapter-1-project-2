#!/usr/bin/env python3
"""Validate an AeroSentinel dataset against the contract the simulation now writes.

    python validate_dataset.py <dataset_root> [--json report.json]

Exit code 0 when the dataset is clean, 1 when it has errors. Warnings do not fail the
run: they describe sampling coverage, which is a training-quality question, not a
correctness one.

The checks are the ones the archive could not answer for itself:

  * every run has a manifest, and the manifest names the run its folder is in;
  * every record carries the CRS it was measured under, and one run uses one origin -
    a run that mixes origins is an error and its records are listed for quarantine,
    never reprojected;
  * capture ids are unique inside a run and label files sit beside their frames;
  * YOLO rows parse, in range, and match the class indices the manifest declares;
  * per-record ground truth is internally consistent, and every instance id it names
    appears in the ground truth timeline.

Read-only: this tool never moves, rewrites or deletes a record.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

MANIFEST_SCHEMA = "aero.dataset_manifest/1"
RECORD_SCHEMA = "aero.sensor_record/1"
TIMELINE_SCHEMA = "aero.disaster_timeline/1"
ORIGIN_TOLERANCE_DEG = 1e-6


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.quarantine: list[dict] = []
        self.stats: Counter = Counter()

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warn(self, message: str) -> None:
        self.warnings.append(message)


def load_json(path: Path, report: Report):
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        report.error(f"{path}: unreadable JSON ({exc})")
        return None


def check_manifest(run_dir: Path, report: Report) -> dict | None:
    path = run_dir / "manifest.json"
    if not path.exists():
        report.error(f"{run_dir.name}: missing manifest.json - the run has no record of its origin, seed or layout")
        return None

    manifest = load_json(path, report)
    if not isinstance(manifest, dict):
        return None

    if manifest.get("schema_version") != MANIFEST_SCHEMA:
        report.error(f"{run_dir.name}: manifest schema_version is {manifest.get('schema_version')!r}, expected {MANIFEST_SCHEMA!r}")
    if manifest.get("run_id") != run_dir.name:
        report.error(f"{run_dir.name}: manifest run_id {manifest.get('run_id')!r} does not match its folder")

    crs = manifest.get("crs")
    if not isinstance(crs, dict):
        report.error(f"{run_dir.name}: manifest has no crs block")
    else:
        for key in ("engine_origin_latitude", "engine_origin_longitude"):
            if not isinstance(crs.get(key), (int, float)):
                report.error(f"{run_dir.name}: manifest crs.{key} is missing")

    taxonomy = manifest.get("label_taxonomy")
    if not isinstance(taxonomy, dict) or not taxonomy.get("classes"):
        report.error(f"{run_dir.name}: manifest declares no label taxonomy")
    return manifest


def declared_classes(manifest: dict | None) -> dict[int, str] | None:
    if not isinstance(manifest, dict):
        return None
    classes = (manifest.get("label_taxonomy") or {}).get("classes")
    if not isinstance(classes, list):
        return None
    return {int(entry["index"]): str(entry["name"]) for entry in classes if "index" in entry}


def check_yolo(path: Path, classes: dict[int, str] | None, report: Report) -> tuple[int, list[int]]:
    """Returns (row count, class indices used). An empty file is a verified negative."""
    label_counts: list[int] = []
    try:
        body = path.read_text(encoding="utf-8")
    except OSError as exc:
        report.error(f"{path}: label file unreadable ({exc})")
        return 0, label_counts

    rows = [line for line in body.splitlines() if line.strip()]
    for number, row in enumerate(rows, start=1):
        fields = row.split()
        if len(fields) != 5:
            report.error(f"{path}: row {number} has {len(fields)} fields, expected 5 (class xc yc w h)")
            continue
        try:
            class_index = int(fields[0])
            values = [float(value) for value in fields[1:]]
        except ValueError:
            report.error(f"{path}: row {number} is not numeric")
            continue
        if classes is not None and class_index not in classes:
            report.error(f"{path}: row {number} uses class {class_index}, which the manifest does not declare")
        if any(value < 0.0 or value > 1.0 for value in values):
            report.error(f"{path}: row {number} has coordinates outside 0..1")
        if values[2] <= 0.0 or values[3] <= 0.0:
            report.error(f"{path}: row {number} has a zero-area box")
        label_counts.append(class_index)
    return len(rows), label_counts


def check_record(record_path: Path, run_id: str, manifest: dict | None, classes: dict[int, str] | None,
                 origins: dict[tuple, list[Path]], seen_ids: dict[tuple, Path], referenced: set[str],
                 report: Report) -> None:
    record = load_json(record_path, report)
    if not isinstance(record, dict):
        return

    report.stats["records"] += 1

    if record.get("schema") != RECORD_SCHEMA:
        report.error(f"{record_path}: schema {record.get('schema')!r}, expected {RECORD_SCHEMA!r}")

    record_run = record.get("scenario_run_id")
    if record_run != run_id:
        report.error(f"{record_path}: scenario_run_id {record_run!r} does not match run folder {run_id!r}")

    sensor = record.get("sensor", "?")
    sample_index = record.get("sample_index")
    capture_key = (str(sensor), sample_index)
    if sample_index is None:
        report.error(f"{record_path}: no sample_index")
    elif capture_key in seen_ids:
        report.error(f"{record_path}: duplicate capture id {capture_key}, already used by {seen_ids[capture_key].name}")
    else:
        seen_ids[capture_key] = record_path

    if not isinstance(record.get("skipped_captures_total"), int):
        report.error(f"{record_path}: skipped_captures_total missing or not an integer")

    crs = record.get("crs")
    if not isinstance(crs, dict):
        report.error(f"{record_path}: no crs block - the record cannot be placed in a frame of reference")
    else:
        key = (crs.get("engine_origin_latitude"), crs.get("engine_origin_longitude"))
        origins[key].append(record_path)

    if record.get("label_taxonomy_version") != (manifest or {}).get("label_taxonomy", {}).get("version"):
        report.error(f"{record_path}: label_taxonomy_version {record.get('label_taxonomy_version')!r} "
                     f"disagrees with the manifest")

    truth = record.get("ground_truth")
    if not isinstance(truth, dict):
        report.error(f"{record_path}: no ground_truth block")
    else:
        instances = truth.get("instances")
        if not isinstance(instances, list):
            report.error(f"{record_path}: ground_truth.instances missing - multi-label truth was not written")
        else:
            if truth.get("hazard_count") != len(instances):
                report.error(f"{record_path}: hazard_count {truth.get('hazard_count')!r} != {len(instances)} entries")
            for entry in instances:
                index = entry.get("label_class_index")
                if classes is not None and index not in classes:
                    report.error(f"{record_path}: ground truth label_class_index {index!r} is not a declared class")
                if entry.get("instance_id"):
                    referenced.add(str(entry["instance_id"]))
                report.stats["labelled_instances"] += 1
            if not instances:
                report.stats["records_without_hazard"] += 1

    frame_status = record.get("frame_status")
    frame_file = record.get("frame_file")
    if frame_file:
        frame_path = record_path.parent / frame_file
        if not frame_path.exists():
            report.error(f"{record_path}: frame_file {frame_file} is missing")
        else:
            report.stats["frames"] += 1
            label_path = frame_path.with_suffix(".txt")
            if not label_path.exists():
                report.error(f"{record_path}: no label file beside {frame_file} - absent is not the same as no hazard")
            else:
                rows, used = check_yolo(label_path, classes, report)
                report.stats["label_files"] += 1
                report.stats["boxes"] += rows
                recorded = record.get("hazards_visible")
                if isinstance(recorded, int) and recorded != rows:
                    report.error(f"{record_path}: record says {recorded} visible hazard(s), label file has {rows}")
                for index in used:
                    report.stats[f"boxes_class_{index}"] += 1
                if rows == 0:
                    report.stats["verified_negatives"] += 1
    elif frame_status in ("export_failed", "backpressure", "disabled"):
        report.stats[f"frame_{frame_status}"] += 1
    elif record.get("annotations") is not None:
        report.error(f"{record_path}: annotations present but no frame_file and no frame_status")


def check_timeline(run_dir: Path, report: Report) -> set[str]:
    instance_ids: set[str] = set()
    for path in run_dir.rglob("disaster_timeline.jsonl"):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            report.error(f"{path}: unreadable ({exc})")
            continue
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                report.error(f"{path}: line {number} is not JSON ({exc})")
                continue
            if entry.get("schema") != TIMELINE_SCHEMA:
                report.error(f"{path}: line {number} schema {entry.get('schema')!r}, expected {TIMELINE_SCHEMA!r}")
            if entry.get("instance_id"):
                instance_ids.add(str(entry["instance_id"]))
            report.stats["timeline_lines"] += 1
    return instance_ids


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate an AeroSentinel dataset directory.")
    parser.add_argument("dataset_root", type=Path)
    parser.add_argument("--json", type=Path, help="write the machine-readable report here")
    args = parser.parse_args()

    root: Path = args.dataset_root
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 1

    report = Report()

    # A run directory is one that contains a manifest, or one that holds run-scoped records.
    run_dirs = sorted({path.parent for path in root.rglob("manifest.json")}
                      | {path.parent for path in root.rglob("*/*/*/*.json")})
    if not run_dirs:
        print(f"no run directories found under {root}", file=sys.stderr)
        return 1

    for run_dir in run_dirs:
        if not run_dir.is_dir():
            continue
        print(f"checking run {run_dir.name}", file=sys.stderr)
        manifest = check_manifest(run_dir, report)
        classes = declared_classes(manifest)

        origins: dict[tuple, list[Path]] = defaultdict(list)
        seen_ids: dict[tuple, Path] = {}
        referenced_ids: set[str] = set()
        for record_path in run_dir.rglob("*.json"):
            if record_path.name == "manifest.json":
                continue
            check_record(record_path, run_dir.name, manifest, classes, origins, seen_ids, referenced_ids, report)

        # One run, one origin. A run that mixes them is ambiguous and its records are quarantined:
        # guessing a reprojection is worse than admitting the provenance is unknown.
        if len(origins) > 1:
            summary = ", ".join(f"({lat}, {lon}) x{len(paths)}" for (lat, lon), paths in origins.items())
            report.error(f"{run_dir.name}: records use {len(origins)} different engine origins: {summary}")
            manifest_origin = (
                (manifest or {}).get("crs", {}).get("engine_origin_latitude"),
                (manifest or {}).get("crs", {}).get("engine_origin_longitude"),
            )
            for origin, paths in origins.items():
                if not all(abs(a - b) <= ORIGIN_TOLERANCE_DEG for a, b in zip(origin, manifest_origin)):
                    for path in paths:
                        report.quarantine.append({
                            "record": str(path.relative_to(root)),
                            "origin": {"latitude": origin[0], "longitude": origin[1]},
                            "manifest_origin": {"latitude": manifest_origin[0], "longitude": manifest_origin[1]},
                        })

        instance_ids = check_timeline(run_dir, report)
        if not instance_ids:
            report.warn(f"{run_dir.name}: no ground truth timeline - the run cannot be scored against its hazards")
        else:
            # A record that labels an instance the timeline never reports cannot be joined back to the
            # run it belongs to, which is exactly how the archive ended up with unjoinable labels.
            for missing in sorted(referenced_ids - instance_ids):
                report.error(f"{run_dir.name}: a record labels instance {missing!r}, which the timeline never reports")

    # Coverage, reported rather than enforced: sparse labelling is a quality problem, not a format one.
    if report.stats["frames"]:
        labelled = report.stats["frames"] - report.stats["verified_negatives"]
        share = 100.0 * labelled / report.stats["frames"]
        if share < 5.0:
            report.warn(f"only {labelled} of {report.stats['frames']} frames carry a box ({share:.1f}%) - "
                        f"check that hazards were live and in view during capture")

    payload = {
        "dataset_root": str(root),
        "stats": dict(report.stats),
        "errors": report.errors,
        "warnings": report.warnings,
        "quarantine": report.quarantine,
        "ok": not report.errors,
    }

    if args.json:
        args.json.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(json.dumps({"ok": payload["ok"], "errors": len(report.errors),
                      "warnings": len(report.warnings), "quarantine": len(report.quarantine)}, indent=2))
    for message in report.errors:
        print(f"ERROR   {message}", file=sys.stderr)
    for message in report.warnings:
        print(f"WARNING {message}", file=sys.stderr)

    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
