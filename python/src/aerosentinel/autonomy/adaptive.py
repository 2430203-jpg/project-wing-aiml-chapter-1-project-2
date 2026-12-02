"""Measured-signal scoring for the mission planner."""
from __future__ import annotations

from dataclasses import dataclass

from aerosentinel_schemas import GeoPoint
from aerosentinel_schemas.experiments import AdaptiveWeights
from aerosentinel_schemas.geo import haversine_m


@dataclass
class ZoneSignals:
    last_visit_s: float | None = None
    risk: float = 0
    risk_at_s: float = -1
    change: float = 0
    uncertainty: float = 1
    unverified: bool = False


def route_score(
    weights: AdaptiveWeights, signals: ZoneSignals, seconds: float, position: GeoPoint,
    candidate: GeoPoint, dock: GeoPoint, battery_pct: float, reserve_pct: float, drain_pct_per_km: float,
) -> dict[str, float] | None:
    distance = haversine_m(position, candidate)
    energy = (distance + haversine_m(candidate, dock)) * drain_pct_per_km / 1000
    if energy + reserve_pct > battery_pct:
        return None
    age = seconds - signals.last_visit_s if signals.last_visit_s is not None else 120
    return {
        "revisit": weights.revisit * min(1, age / 120),
        "risk": weights.risk * signals.risk if seconds - signals.risk_at_s <= 120 else 0,
        "change": weights.change * signals.change,
        "uncertainty": weights.uncertainty * signals.uncertainty,
        "verification": weights.verification * signals.unverified,
        "travel": -weights.travel * min(1, distance / 500),
        "energy": -weights.energy * energy / max(0.01, battery_pct - reserve_pct),
    }
