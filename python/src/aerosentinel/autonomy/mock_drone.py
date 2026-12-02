"""C1: MockDrone - kinematic drone with a battery model, driven by any `World`."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from aerosentinel_schemas import (
    DroneError,
    DroneInterface,
    DroneMode,
    DroneState,
    GeoPoint,
    Observation,
    SensorType,
)
from aerosentinel_schemas.geo import haversine_m

from aerosentinel.autonomy.clock import Clock
from aerosentinel.geosim.world import World


class MockDrone(DroneInterface):
    def __init__(self, world: World, clock: Clock, dock_position: GeoPoint, *,
                 battery_pct: float = 100.0, drain_pct_per_km: float = 4.0) -> None:
        if not 0 <= battery_pct <= 100:
            raise ValueError("battery_pct must be between 0 and 100")
        if drain_pct_per_km < 0:
            raise ValueError("drain_pct_per_km must be non-negative")
        self.world, self.clock, self.dock_position = world, clock, dock_position
        self.drain_pct_per_km = drain_pct_per_km
        self._pos, self._battery, self._mode = dock_position, battery_pct, DroneMode.DOCKED

    def _move(self, target: GeoPoint, speed_mps: float) -> None:
        if speed_mps <= 0:
            raise ValueError("speed_mps must be positive")
        dist = haversine_m(self._pos, target)
        cost = dist / 1000 * self.drain_pct_per_km
        if cost > self._battery:
            self._mode = DroneMode.ERROR
            raise DroneError("battery depleted in flight")
        self.clock.advance(timedelta(seconds=dist / speed_mps))
        self._battery -= cost
        self._pos = target

    def fly_to(self, point: GeoPoint, speed_mps: float = 10.0) -> None:
        self._mode = DroneMode.FLYING
        self._move(point, speed_mps)

    def move_for(self, point: GeoPoint, speed_mps: float, seconds: float) -> bool:
        """Move within one externally clocked slice and return whether the target was reached."""
        distance = haversine_m(self._pos, point)
        fraction = min(1.0, speed_mps * seconds / distance) if distance else 1.0
        cost = distance * fraction / 1000 * self.drain_pct_per_km
        if cost > self._battery:
            self._mode = DroneMode.ERROR
            raise DroneError("battery depleted in flight")
        self._battery -= cost
        self._mode = DroneMode.DOCKED if fraction == 1 and point == self.dock_position else DroneMode.FLYING
        self._pos = point if fraction == 1 else GeoPoint(
            lat=self._pos.lat + (point.lat - self._pos.lat) * fraction,
            lon=self._pos.lon + (point.lon - self._pos.lon) * fraction,
            alt_m=point.alt_m,
        )
        return fraction == 1

    def get_state(self) -> DroneState:
        return DroneState(position=self._pos, battery_pct=self._battery, mode=self._mode, timestamp=self.clock.now())

    def capture(self, sensors: Sequence[SensorType], *, region_id: str, zone_id: str, patrol_id: str) -> list[Observation]:
        t = self.clock.now()
        samples = self.world.sample(self._pos, t, list(sensors))
        return [Observation(region_id=region_id, zone_id=zone_id, patrol_id=patrol_id, sensor=s,
                            timestamp=t, position=self._pos, readings=samples.get(s, {})) for s in sensors]

    def dock(self) -> None:
        self._move(self.dock_position, 10.0)
        self._mode = DroneMode.DOCKED

    def battery_level(self) -> float:
        return self._battery

    # --- used by DockSimulator only (not part of DroneInterface) ---
    def _charge(self, pct: float) -> None:
        self._battery = min(100.0, self._battery + pct)
