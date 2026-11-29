"""C2: dock & battery simulator. Decides readiness and charge duration."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from aerosentinel.autonomy.mock_drone import MockDrone


@dataclass
class DockSimulator:
    charge_pct_per_min: float = 2.0
    ready_pct: float = 95.0

    def __post_init__(self) -> None:
        if self.charge_pct_per_min <= 0:
            raise ValueError("charge_pct_per_min must be positive")
        if not 0 <= self.ready_pct <= 100:
            raise ValueError("ready_pct must be between 0 and 100")

    def is_ready(self, battery_pct: float) -> bool:
        return battery_pct >= self.ready_pct

    def recharge(self, drone: MockDrone) -> timedelta:
        """Charge the mock drone to full; advances the sim clock. Returns time spent."""
        need = 100.0 - drone.battery_level()
        dt = timedelta(minutes=need / self.charge_pct_per_min)
        drone.clock.advance(dt)
        drone._charge(need)
        return dt
