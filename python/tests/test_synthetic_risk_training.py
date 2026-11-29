import numpy as np

from scripts.train_synthetic_risk import (
    INPUT_NAMES,
    SYNTHETIC_HAZARDS,
    build_synthetic_windows,
)


def test_synthetic_windows_are_labeled_and_seed_identified():
    features, targets, scenario_ids = build_synthetic_windows(
        seeds=8,
        zones_per_seed=2,
        days=180,
        window_steps=10,
        horizon_days=3,
    )

    assert features.shape[1:] == (10, len(INPUT_NAMES))
    assert targets.shape == (len(features), len(SYNTHETIC_HAZARDS))
    assert set(scenario_ids.tolist()) == set(range(8))
    assert np.isin(targets, (0.0, 1.0)).all()
    assert targets.sum(axis=0).all()


def test_synthetic_training_requires_enough_seed_scenarios():
    try:
        build_synthetic_windows(seeds=4)
    except ValueError as exc:
        assert "at least 5 seeds" in str(exc)
    else:
        raise AssertionError("Expected validation scenario-count guard")
