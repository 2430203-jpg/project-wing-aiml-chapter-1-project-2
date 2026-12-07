"""Runtime model selection, provenance and causal temporal inference."""
from __future__ import annotations

import hashlib
import os
import tempfile
from collections import deque
from copy import copy
from pathlib import Path
from typing import Any

import numpy as np
from aerosentinel_schemas import Detection, HazardType, Observation
from aerosentinel_schemas.experiments import MissionPlan, ModelIdentity

from aerosentinel.intelligence.risk import BaselineRiskModel
from aerosentinel.intelligence.unreal_dataset import FEATURE_NAMES, INPUT_NAMES, FeatureHistory
from aerosentinel.perception.detection import ThresholdDetector, YoloDetector
from aerosentinel.storage.image_store import ImageStore


def checkpoint(variable: str) -> Path:
    configured = os.getenv(variable)
    if not configured:
        raise ValueError(f"Set {variable} to a compatible local checkpoint or select the baseline model")
    path = Path(configured)
    if not path.is_file():
        raise ValueError(f"{variable} checkpoint was not found: {path.name}")
    return path


def fingerprint(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class StoredImageDetector:
    """Pass only RGB frames from configured local media to an image detector."""

    def __init__(self, detector: YoloDetector, images: ImageStore) -> None:
        self.detector, self.images = detector, images
    def supports_observation(self, observation: Observation) -> bool:
        uri = observation.image_uri

        return (
            observation.sensor == "rgb"
            and uri is not None
            and uri.startswith("/media/")
        )

    # Retrieve hazards supported by the loaded YOLO model
    @property
    def supported_hazards(self):
        return {
            self.detector.CLASS_TO_HAZARD[name].value
            for name in self.detector.model.names.values()
            if name in self.detector.CLASS_TO_HAZARD
        }
    # Retrieve the current detection model version
    @property
    def version(self):
        return self.detector.version

    def detect(self, observation: Observation) -> list[Detection]:
        uri=observation.image_uri
        if uri is None or not self.supports_observation(observation):
            return []
        key = uri.removeprefix("/media/")
        content, _ = self.images.get(key)
        with tempfile.TemporaryDirectory(prefix="aero-frame-") as work:
            path = Path(work) / f"frame{Path(key).suffix}"
            path.write_bytes(content)
            return self.detector.detect(observation.model_copy(update={"image_uri": str(path)}))


class TemporalInference:
    def __init__(self, path: Path) -> None:
        from aerosentinel.intelligence.risk_lstm import load_predictor

        self.predictor = load_predictor(path)
        metadata = self.predictor.metadata
        try:
            self.steps = int(metadata["window_steps"])
            self.gap = float(metadata["max_gap_seconds"])
            self.freshness = float(metadata["max_staleness_seconds"])
            self.horizon = float(metadata["horizon_seconds"])
            if (
                tuple(metadata["feature_names"]) != FEATURE_NAMES or tuple(metadata["input_names"]) != INPUT_NAMES
                or self.predictor.model.n_features != len(INPUT_NAMES)
                or len(self.predictor.means) != len(FEATURE_NAMES)
                or not 2 <= self.steps <= 3600
                or not np.isfinite([self.gap, self.freshness, self.horizon]).all()
                or self.gap <= 0 or self.freshness < 0 or self.horizon <= 0
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Checkpoint metadata does not match the runtime feature and timing contract") from exc
        self.history: dict[str, tuple[FeatureHistory, deque]] = {}
        digest = fingerprint(path)
        self.identity = ModelIdentity(
            identifier="lstm", version=f"aerosentinel-risk/1:{digest[:12]}",
            configuration={"file": path.name, "sha256": digest, "window_steps": self.steps,
                           "max_gap_s": self.gap, "max_staleness_s": self.freshness},
            required_inputs=list(INPUT_NAMES), supported_hazards=metadata["hazard_names"],
            horizon_s=self.horizon,
        )

    def predict(self, zone: str, seconds: float, observations: list[Observation]) -> dict[str, float] | None:
        if not observations:
            return None
        if zone not in self.history:
            self.history[zone] = FeatureHistory(self.freshness), deque(maxlen=self.steps)
        history, rows = self.history[zone]
        values = {key: value for observation in observations for key, value in observation.readings.items()}
        rows.append((seconds, history.row(seconds, [values.get(key) for key in FEATURE_NAMES])))
        if len(rows) < self.steps:
            return None
        times = [time for time, _ in rows]
        if any(b - a > self.gap for a, b in zip(times, times[1:])):
            return None
        return self.predictor.predict_proba(np.stack([row for _, row in rows]))


class MissionModels:
    def __init__(self, plan: MissionPlan, *, has_images: bool = False) -> None:
        self.detector: Any = ThresholdDetector()
        self.detector_identity = ModelIdentity(
            identifier="threshold", version=self.detector.version,
            configuration={"flood_threshold_m": self.detector.thr},
            required_inputs=["water_depth_m or hazard-specific scalar evidence"],
            supported_hazards=[item.value for item in HazardType],
        )
        self.risk = BaselineRiskModel()
        self.temporal = None
        self.risk_identity = ModelIdentity(
            identifier="baseline", version=self.risk.version, horizon_s=86400,
            configuration={"missing_policy": "unavailable", "forecast_alert_threshold": 0.7},
            required_inputs=["water_depth_m (two recent captures)", "rainfall_mm_per_hour", "soil_moisture_fraction"],
            supported_hazards=["flood"],
        )
        try:
            if plan.detector == "yolo":
                path = checkpoint("AEROSENTINEL_YOLO_CHECKPOINT")
                if not has_images:
                    raise ValueError("YOLO requires RGB frames. The numerical simulator supplies scalar readings only")
                digest = fingerprint(path)
                self.detector = YoloDetector(str(path))
                self.detector.version = f"yolo:{digest[:12]}"
                self.detector_identity = ModelIdentity(
                    identifier="yolo", version=self.detector.version,
                    configuration={"file": path.name, "sha256": digest, "confidence": self.detector.conf},
                    required_inputs=["rgb image"], supported_hazards=sorted({
                        self.detector.CLASS_TO_HAZARD[name].value
                        for name in self.detector.model.names.values()
                        if name in self.detector.CLASS_TO_HAZARD
                    }),
                )
            if plan.risk_model == "lstm":
                self.temporal = TemporalInference(checkpoint("AEROSENTINEL_LSTM_CHECKPOINT"))
                self.risk_identity = self.temporal.identity
        except ImportError as exc:
            raise ValueError("Install the optional python[ml] dependencies for the selected model") from exc
        except Exception as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError(f"Selected checkpoint could not be loaded ({type(exc).__name__}): {exc}") from exc

    def for_run(self) -> MissionModels:
        """Share loaded weights while keeping the causal sample histories per run."""
        models = copy(self)
        if self.temporal is not None:
            models.temporal = copy(self.temporal)
            models.temporal.history = {}
        return models
