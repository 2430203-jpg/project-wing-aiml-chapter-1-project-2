"""Train and hold out a simulation-only flood/fire temporal-risk model."""
from __future__ import annotations

import argparse
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from aerosentinel.datagen.generator import generate_history
from aerosentinel.intelligence.unreal_dataset import FEATURE_NAMES
from aerosentinel_schemas import GeoPoint, HazardType

SYNTHETIC_HAZARDS = ("flood", "fire")
SYNTHETIC_FEATURE_NAMES = FEATURE_NAMES + ("surface_temp_c",)
INPUT_NAMES = SYNTHETIC_FEATURE_NAMES + tuple(
    f"{name}_available" for name in SYNTHETIC_FEATURE_NAMES
)
_READING_FEATURES = {
    "rain_mm_h": "rainfall_mm_per_hour",
    "soil_moisture": "soil_moisture_fraction",
    "water_level_m": "water_depth_m",
    "temperature_c": "air_temperature_c",
    "wind_speed_m_s": "wind_speed_mps",
    "surface_temp_c": "surface_temp_c",
}


def build_synthetic_windows(
    *,
    seeds: int = 16,
    zones_per_seed: int = 6,
    days: int = 365,
    window_steps: int = 14,
    horizon_days: int = 3,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Create labeled daily windows from held-out deterministic simulator seeds."""
    if seeds < 5 or zones_per_seed < 1 or days <= window_steps + horizon_days:
        raise ValueError("use at least 5 seeds, one zone, and enough days for the requested windows")
    if window_steps < 2 or horizon_days < 1:
        raise ValueError("window_steps must be at least 2 and horizon_days must be positive")

    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    zone_ids = [f"zone-{index:02}" for index in range(zones_per_seed)]
    origin = GeoPoint(lat=22.5, lon=88.3)
    windows: list[np.ndarray] = []
    targets: list[np.ndarray] = []
    scenario_ids: list[int] = []

    for seed in range(seeds):
        observations, truths = generate_history(
            "synthetic-region",
            zone_ids,
            origin,
            days=days,
            start=start,
            seed=seed,
        )
        values_by_zone = {
            zone_id: [[None] * len(SYNTHETIC_FEATURE_NAMES) for _ in range(days)]
            for zone_id in zone_ids
        }
        for observation in observations:
            day = (observation.timestamp.date() - start.date()).days
            if not 0 <= day < days:
                continue
            day_values = values_by_zone[observation.zone_id][day]
            for source, target in _READING_FEATURES.items():
                value = observation.readings.get(source)
                if value is not None:
                    feature_index = SYNTHETIC_FEATURE_NAMES.index(target)
                    day_values[feature_index] = float(value)

        truths_by_zone = {zone_id: [] for zone_id in zone_ids}
        for truth in truths:
            truths_by_zone[truth.zone_id].append(truth)

        for zone_id in zone_ids:
            daily_values = values_by_zone[zone_id]
            raw_features = np.zeros((days, len(INPUT_NAMES)), dtype=np.float32)
            for day, feature_values in enumerate(daily_values):
                for feature_index, value in enumerate(feature_values):
                    if value is not None:
                        raw_features[day, feature_index] = value
                        raw_features[day, len(SYNTHETIC_FEATURE_NAMES) + feature_index] = 1.0

            onset_labels = np.zeros((days, len(SYNTHETIC_HAZARDS)), dtype=np.float32)
            previous = {HazardType.FLOOD: False, HazardType.FIRE: False}
            for truth in truths_by_zone[zone_id]:
                current = {HazardType.FLOOD: truth.flood, HazardType.FIRE: truth.fire}
                for index, hazard in enumerate((HazardType.FLOOD, HazardType.FIRE)):
                    onset_labels[truth.day, index] = float(current[hazard] and not previous[hazard])
                previous = current

            final_input_day = days - horizon_days
            for end_day in range(window_steps - 1, final_input_day):
                windows.append(raw_features[end_day - window_steps + 1:end_day + 1])
                targets.append(onset_labels[end_day + 1:end_day + horizon_days + 1].max(axis=0))
                scenario_ids.append(seed)

    if not windows:
        raise ValueError("synthetic generator produced no temporal training windows")
    return (
        np.stack(windows).astype(np.float32),
        np.stack(targets).astype(np.float32),
        np.asarray(scenario_ids, dtype=np.int64),
    )


def _classification_metrics(probabilities: np.ndarray, targets: np.ndarray) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for index, hazard in enumerate(SYNTHETIC_HAZARDS):
        actual = targets[:, index].astype(bool)
        predicted = probabilities[:, index] >= 0.5
        true_positive = int(np.count_nonzero(predicted & actual))
        false_positive = int(np.count_nonzero(predicted & ~actual))
        false_negative = int(np.count_nonzero(~predicted & actual))
        precision = true_positive / (true_positive + false_positive) if true_positive + false_positive else 0.0
        recall = true_positive / (true_positive + false_negative) if true_positive + false_negative else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        result[hazard] = {
            "samples": len(actual),
            "positives": int(actual.sum()),
            "negatives": int((~actual).sum()),
            "precision_at_0_5": precision,
            "recall_at_0_5": recall,
            "f1_at_0_5": f1,
            "brier_score": float(np.mean((probabilities[:, index] - targets[:, index]) ** 2)),
        }
    return result


def train_synthetic_model(
    *,
    output: str | Path = "models/aerosentinel-risk-synthetic.pt",
    seeds: int = 16,
    zones_per_seed: int = 6,
    days: int = 365,
    window_steps: int = 14,
    horizon_days: int = 3,
    epochs: int = 30,
    batch_size: int = 128,
    validation_fraction: float = 0.2,
    seed: int = 42,
    device: str = "auto",
) -> dict[str, Any]:
    """Fit on simulator seeds and evaluate only on separate held-out seeds."""
    if epochs < 1 or batch_size < 1 or not 0 < validation_fraction < 1:
        raise ValueError("epochs and batch_size must be positive; validation_fraction must be between 0 and 1")
    try:
        import torch
        from torch import nn
    except ImportError as exc:
        raise RuntimeError("Install a Python/PyTorch-compatible environment with `pip install -e \"python[ml]\"`.") from exc

    features, targets, scenario_ids = build_synthetic_windows(
        seeds=seeds,
        zones_per_seed=zones_per_seed,
        days=days,
        window_steps=window_steps,
        horizon_days=horizon_days,
    )
    rng = random.Random(seed)
    available_seeds = sorted(set(int(value) for value in scenario_ids))
    validation_count = max(1, min(len(available_seeds) - 1, round(len(available_seeds) * validation_fraction)))
    validation_seeds = set(rng.sample(available_seeds, validation_count))
    train_indices = np.flatnonzero(~np.isin(scenario_ids, list(validation_seeds)))
    validation_indices = np.flatnonzero(np.isin(scenario_ids, list(validation_seeds)))
    if len(train_indices) == 0 or len(validation_indices) == 0:
        raise ValueError("seed split produced an empty training or validation set")

    train_targets = targets[train_indices]
    validation_targets = targets[validation_indices]
    for index, hazard in enumerate(SYNTHETIC_HAZARDS):
        if not train_targets[:, index].any() or not validation_targets[:, index].any():
            raise ValueError(f"held-out seed split must contain positive {hazard} examples in both partitions")
        if train_targets[:, index].all() or validation_targets[:, index].all():
            raise ValueError(f"held-out seed split must contain negative {hazard} examples in both partitions")

    continuous_count = len(SYNTHETIC_FEATURE_NAMES)
    training_values = features[train_indices, :, :continuous_count]
    available = features[train_indices, :, continuous_count:] > 0.5
    means = np.zeros(continuous_count, dtype=np.float32)
    scales = np.ones(continuous_count, dtype=np.float32)
    for index in range(continuous_count):
        observed = training_values[:, :, index][available[:, :, index]]
        if observed.size:
            means[index] = float(observed.mean())
            standard_deviation = float(observed.std())
            scales[index] = standard_deviation if standard_deviation > 1e-6 else 1.0

    normalized = features.copy()
    normalized[:, :, :continuous_count] = (
        normalized[:, :, :continuous_count] - means
    ) / scales
    train_x = torch.as_tensor(normalized[train_indices])
    train_y = torch.as_tensor(train_targets)
    validation_x = torch.as_tensor(normalized[validation_indices])
    validation_y = torch.as_tensor(validation_targets)
    target_device = torch.device(
        "cuda" if device == "auto" and torch.cuda.is_available()
        else "cpu" if device == "auto"
        else device
    )

    torch.manual_seed(seed)
    np.random.seed(seed)
    model_config = {
        "n_features": len(INPUT_NAMES),
        "n_hazards": len(SYNTHETIC_HAZARDS),
        "hidden": 64,
        "layers": 1,
        "dropout": 0.0,
    }
    from aerosentinel.intelligence.risk_lstm import LSTMRiskNet

    model = LSTMRiskNet(**model_config).to(target_device)
    train_x = train_x.to(target_device)
    train_y = train_y.to(target_device)
    validation_x = validation_x.to(target_device)
    validation_y = validation_y.to(target_device)
    positives = train_y.sum(dim=0)
    negatives = len(train_y) - positives
    positive_weights = torch.clamp(negatives / positives, min=1.0, max=20.0)
    loss_function = nn.BCEWithLogitsLoss(pos_weight=positive_weights)
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)

    best_loss = math.inf
    best_state: dict[str, torch.Tensor] | None = None
    best_epoch = 0
    stale_epochs = 0
    train_losses: list[float] = []
    validation_losses: list[float] = []
    patience = min(7, max(3, epochs // 4))
    for epoch in range(1, epochs + 1):
        model.train()
        order = torch.randperm(len(train_x), device=target_device)
        epoch_loss = 0.0
        for start_index in range(0, len(order), batch_size):
            batch = order[start_index:start_index + batch_size]
            optimizer.zero_grad(set_to_none=True)
            loss = loss_function(model.forward_logits(train_x[batch]), train_y[batch])
            loss.backward()
            optimizer.step()
            epoch_loss += float(loss.item()) * len(batch)
        train_losses.append(epoch_loss / len(train_x))

        model.eval()
        with torch.no_grad():
            validation_loss = float(
                loss_function(model.forward_logits(validation_x), validation_y).item()
            )
        validation_losses.append(validation_loss)
        if validation_loss < best_loss:
            best_loss = validation_loss
            best_state = {key: value.detach().cpu().clone() for key, value in model.state_dict().items()}
            best_epoch = epoch
            stale_epochs = 0
        else:
            stale_epochs += 1
            if stale_epochs >= patience:
                break

    if best_state is None:
        raise RuntimeError("Synthetic training did not produce a valid checkpoint")
    model.load_state_dict(best_state)
    model.eval()
    with torch.no_grad():
        probabilities = torch.sigmoid(model.forward_logits(validation_x)).cpu().numpy()

    metrics = _classification_metrics(probabilities, validation_targets)
    metadata = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "training_dataset": "aerosentinel-2d-synthetic/1",
        "validation_scope": "held-out scenario seeds from the same synthetic generator",
        "deployable": False,
        "feature_names": list(SYNTHETIC_FEATURE_NAMES),
        "input_names": list(INPUT_NAMES),
        "hazard_names": list(SYNTHETIC_HAZARDS),
        "window_steps": window_steps,
        "forecast_horizon_days": horizon_days,
        "scenario_count": len(available_seeds),
        "training_scenario_count": len(available_seeds) - validation_count,
        "validation_scenario_count": validation_count,
        "training_scenarios": sorted(set(int(value) for value in scenario_ids[train_indices])),
        "validation_scenarios": sorted(validation_seeds),
        "window_count": len(features),
        "training_window_count": len(train_indices),
        "validation_window_count": len(validation_indices),
        "best_epoch": best_epoch,
        "validation_loss": best_loss,
        "device": str(target_device),
        "training_positive_counts": {
            hazard: int(train_targets[:, index].sum())
            for index, hazard in enumerate(SYNTHETIC_HAZARDS)
        },
        "validation_metrics": metrics,
    }
    artifact = {
        "artifact_format": "aerosentinel-risk/1",
        "model_config": model_config,
        "state_dict": best_state,
        "feature_means": means.tolist(),
        "feature_scales": scales.tolist(),
        "metadata": metadata,
        "validation_metrics": metrics,
    }

    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(output_path.name + ".tmp")
    try:
        torch.save(artifact, temporary_path)
        temporary_path.replace(output_path)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise

    metrics_path = output_path.with_suffix(output_path.suffix + ".metrics.json")
    metrics_document = {
        "metadata": metadata,
        "training_loss": train_losses,
        "validation_loss_by_epoch": validation_losses,
        "validation_metrics": metrics,
    }
    metrics_path.write_text(json.dumps(metrics_document, indent=2, allow_nan=False), encoding="utf-8")
    return {"artifact": str(output_path), "metrics": str(metrics_path), **metrics_document}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default="models/aerosentinel-risk-synthetic.pt")
    parser.add_argument("--seeds", type=int, default=16)
    parser.add_argument("--zones-per-seed", type=int, default=6)
    parser.add_argument("--days", type=int, default=365)
    parser.add_argument("--window-steps", type=int, default=14)
    parser.add_argument("--horizon-days", type=int, default=3)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--validation-fraction", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--device", default="auto")
    args = parser.parse_args()
    try:
        result = train_synthetic_model(
            output=args.output,
            seeds=args.seeds,
            zones_per_seed=args.zones_per_seed,
            days=args.days,
            window_steps=args.window_steps,
            horizon_days=args.horizon_days,
            epochs=args.epochs,
            batch_size=args.batch_size,
            validation_fraction=args.validation_fraction,
            seed=args.seed,
            device=args.device,
        )
    except (ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
