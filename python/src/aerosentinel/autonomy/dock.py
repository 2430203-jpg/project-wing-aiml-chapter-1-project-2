"""C2: dock & battery simulator. Decides readiness and charge duration."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel_schemas import DroneMode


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
        if not 0 <= battery_pct <= 100:
            raise ValueError("Battery percentage must be between 0 and 100")
        return battery_pct >= self.ready_pct

    def is_docked(self, drone: MockDrone) -> bool:
        return drone.get_state().mode == DroneMode.DOCKED

    def recharge(self, drone: MockDrone) -> timedelta:
        """Charge the drone to 100% only when docked."""
        if not self.is_docked(drone):
            raise RuntimeError("Drone must be docked before charging")

        battery = drone.battery_level()

        if not 0 <= battery <= 100:
            raise ValueError("Invalid battery percentage")

        need = 100.0 - battery

        if need == 0:
            return timedelta(0)

        dt = timedelta(minutes=need / self.charge_pct_per_min)
        drone.clock.advance(dt)
        drone._charge(need)

        return dt

