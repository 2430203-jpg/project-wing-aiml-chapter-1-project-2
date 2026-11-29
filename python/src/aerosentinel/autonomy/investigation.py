"""C5: Patrol <-> Investigate state machine: approach, orbit, re-capture, verify."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from enum import StrEnum

from aerosentinel_schemas import (
    DroneError,
    DroneInterface,
    GeoPoint,
    HazardType,
    Observation,
    SensorType,
    VerifiedAnomaly,
    new_id,
)
from aerosentinel_schemas.geo import haversine_m, offset

# verifier(observations) -> (verified, confidence, hazard)
Verifier = Callable[[list[Observation]], tuple[bool, float, HazardType | None]]


class State(StrEnum):
    PATROL = "patrol"
    APPROACH = "approach"
    ORBIT = "orbit"
    VERIFY = "verify"


class InvestigationController:
    def __init__(self, drone: DroneInterface, verifier: Verifier, *, orbit_radius_m: float = 30.0,
                 alt_m: float = 25.0, sensors: Sequence[SensorType] = (SensorType.WATER_LEVEL, SensorType.RGB),
                 minimum_battery_pct: float = 20.0, estimated_drain_pct_per_km: float = 4.0,
                 dock_position: GeoPoint | None = None) -> None:
        if orbit_radius_m <= 0 or alt_m < 0:
            raise ValueError("orbit_radius_m must be positive and alt_m must be non-negative")
        if not 0 <= minimum_battery_pct <= 100 or estimated_drain_pct_per_km < 0:
            raise ValueError("battery reserve and estimated drain are invalid")
        self.drone, self.verifier, self.r, self.alt, self.sensors = drone, verifier, orbit_radius_m, alt_m, sensors
        self.minimum_battery_pct = minimum_battery_pct
        self.estimated_drain_pct_per_km = estimated_drain_pct_per_km
        self.dock_position = dock_position or getattr(drone, "dock_position", None)
        self.state = State.PATROL

    def investigate(self, anomaly_id: str, target: GeoPoint, region_id: str, zone_id: str) -> VerifiedAnomaly:
        approach = offset(target, alt_m=self.alt)
        orbit_points = [
            offset(target, north_m=north, east_m=east, alt_m=self.alt)
            for north, east in ((self.r, 0), (0, self.r), (-self.r, 0), (0, -self.r))
        ]
        state = self.drone.get_state()
        route_points = [state.position, approach, *orbit_points]
        if self.dock_position is not None:
            route_points.append(self.dock_position)
        flight_distance_m = sum(
            haversine_m(start, end)
            for start, end in zip(route_points, route_points[1:])
        )
        required_battery = flight_distance_m / 1000 * self.estimated_drain_pct_per_km + self.minimum_battery_pct
        if state.battery_pct < required_battery:
            self.drone.dock()
            raise DroneError(
                f"investigation requires {required_battery:.1f}% battery including reserve; "
                f"only {state.battery_pct:.1f}% available"
            )

        pid, evidence = new_id("inv"), []
        try:
            self.state = State.APPROACH
            self.drone.fly_to(approach)
            self.state = State.ORBIT
            for point in orbit_points:
                self.drone.fly_to(point, speed_mps=5.0)
                return_battery = self.minimum_battery_pct
                if self.dock_position is not None:
                    return_battery += (
                        haversine_m(point, self.dock_position)
                        / 1000
                        * self.estimated_drain_pct_per_km
                    )
                if self.drone.battery_level() < return_battery:
                    self.drone.dock()
                    raise DroneError(
                        "investigation returned to dock after reaching the battery reserve"
                    )
                evidence += self.drone.capture(
                    self.sensors, region_id=region_id, zone_id=zone_id, patrol_id=pid
                )
            self.state = State.VERIFY
            verified, conf, hazard = self.verifier(evidence)
            return VerifiedAnomaly(
                anomaly_id=anomaly_id,
                verified=verified,
                hazard=hazard,
                confidence=conf,
                evidence_observation_ids=[o.id for o in evidence],
            )
        finally:
            self.state = State.PATROL
