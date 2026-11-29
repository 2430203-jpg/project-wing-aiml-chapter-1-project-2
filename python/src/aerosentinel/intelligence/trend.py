"""D3: trend & anomaly detection on per-zone time series."""
from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime

import numpy as np
from aerosentinel_schemas import AnomalyEvent, Observation, utcnow


def zscore_latest(series: list[float], window: int = 30) -> float:
    """z-score of the last value against the preceding window."""
    if window < 1:
        raise ValueError("window must be positive")
    values = _finite_values(series)
    if len(values) < 3:
        return 0.0
    hist = np.asarray(values[-window - 1:-1])
    sd = hist.std() or 1e-9
    return float((values[-1] - hist.mean()) / sd)


def cusum_change(series: list[float], k: float = 0.5, h: float = 5.0) -> bool:
    """One-sided CUSUM for upward drift (accelerating change)."""
    x = np.asarray(_finite_values(series))
    if len(x) < 5:
        return False
    baseline_end = max(3, len(x) // 2)
    baseline = x[:baseline_end]
    z = (x[baseline_end:] - baseline.mean()) / (baseline.std() or 1e-9)
    s = 0.0
    for v in z:
        s = max(0.0, s + v - k)
        if s > h:
            return True
    return False


def detect_anomalies(region_id: str, zone_id: str, metric: str, series: list[float],
                     z_thr: float = 3.0, timestamp: datetime | None = None) -> list[AnomalyEvent]:
    events = []
    z = zscore_latest(series)
    event_time = timestamp or utcnow()
    if abs(z) >= z_thr:
        events.append(AnomalyEvent(region_id=region_id, zone_id=zone_id, metric=metric, method="zscore",
                                   score=z, timestamp=event_time))
    if cusum_change(series):
        events.append(AnomalyEvent(region_id=region_id, zone_id=zone_id, metric=metric, method="cusum",
                                   score=1.0, timestamp=event_time, note="sustained upward drift"))
    return events


def detect_zone_anomalies(
    observations: Iterable[Observation],
    z_thr: float = 3.0,
    metrics: set[str] | None = None,
) -> list[AnomalyEvent]:
    """Detect anomalies per region/zone/reading from repository observations.

    The input may contain multiple zones and sparse sensor readings; each metric
    uses only observations that include that reading, in timestamp order.
    """
    grouped: dict[tuple[str, str, str], list[tuple[datetime, float]]] = defaultdict(list)
    for observation in observations:
        for metric, raw_value in observation.readings.items():
            if metrics is not None and metric not in metrics:
                continue
            if math.isfinite(raw_value):
                grouped[(observation.region_id, observation.zone_id, metric)].append(
                    (observation.timestamp, raw_value)
                )

    events = []
    for (region_id, zone_id, metric), samples in sorted(grouped.items()):
        samples.sort(key=lambda sample: sample[0])
        events.extend(
            detect_anomalies(
                region_id,
                zone_id,
                metric,
                [value for _, value in samples],
                z_thr=z_thr,
                timestamp=samples[-1][0],
            )
        )
    return events


def _finite_values(series: Iterable[float]) -> list[float]:
    return [float(value) for value in series if math.isfinite(value)]


def fit_isolation_forest(X: np.ndarray, contamination: float = 0.02):
    from sklearn.ensemble import IsolationForest  # needs the [ml] extra
    return IsolationForest(contamination=contamination, random_state=0).fit(X)
