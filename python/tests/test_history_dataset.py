import json
from datetime import date

import numpy as np
import pytest
from aerosentinel.datagen.history_dataset import PARTITIONS, export_history, read_histories, read_manifest
from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.storage.repository import InMemoryRepository
from aerosentinel_schemas import Observation

from scripts.train_synthetic_risk import INPUT_NAMES, SYNTHETIC_HAZARDS, _build_windows


def test_exported_history_replays_into_ingestion_and_forecast_windows(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    options = dict(days=24, seeds=5, zones_per_seed=2, seed=9, start=date(2025, 6, 3))
    export_history(first, **options)
    export_history(second, **options)
    for path in first.rglob("*.json*"):
        assert path.read_bytes() == (second / path.relative_to(first)).read_bytes()

    manifest = read_manifest(first)
    used_seeds = set()
    for split in PARTITIONS:
        summary = manifest.splits[split]
        assert summary.seeds
        assert used_seeds.isdisjoint(summary.seeds)
        used_seeds.update(summary.seeds)
        assert summary.observation_count == len(summary.seeds) * 24 * 2 * 6
        assert summary.label_count == len(summary.seeds) * 24 * 2
        histories = list(read_histories(first, manifest, (split,)))
        features, targets, seed_ids = _build_windows(histories, window_steps=14, horizon_days=3)
        assert features.shape == (len(summary.seeds) * 2 * 8, 14, len(INPUT_NAMES))
        assert targets.shape == (len(features), len(SYNTHETIC_HAZARDS))
        assert set(seed_ids) == set(summary.seeds)
        rainfall_available = INPUT_NAMES.index("rainfall_mm_per_hour_available")
        assert np.all(features[:, :, rainfall_available] == 1)

    seed = manifest.splits["test"].seeds[0]
    observations = first / "test" / f"seed-{seed}" / "observations.jsonl"
    rows = [json.loads(line) for line in observations.read_text(encoding="utf-8").splitlines()]
    assert set(rows[0]) == Observation.model_fields.keys()
    assert rows[0]["readings"].keys() == {"rainfall_mm_per_hour"}
    repo = InMemoryRepository()
    report = ingest_observations(rows, repo)
    assert report.accepted == 24 * 2 * 6
    assert report.rejected == []
    assert len(repo.observations(rows[0]["zone_id"])) == 24 * 6


def test_history_rejects_duplicate_observations_and_overlapping_splits(tmp_path):
    root = tmp_path / "dataset"
    manifest = export_history(root, days=3, seeds=3, zones_per_seed=1)
    seed = manifest.splits["test"].seeds[0]
    path = root / "test" / f"seed-{seed}" / "observations.jsonl"
    rows = path.read_bytes().splitlines(keepends=True)
    rows[-1] = rows[0]
    path.write_bytes(b"".join(rows))
    with pytest.raises(ValueError, match="duplicate or misaligned observations"):
        list(read_histories(root, manifest, ("test",)))

    manifest.splits["train"].seeds.append(seed)
    (root / "manifest.json").write_text(manifest.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="unique across partitions"):
        read_manifest(root)

    with pytest.raises(FileExistsError):
        export_history(root, days=3, seeds=3, zones_per_seed=1)
