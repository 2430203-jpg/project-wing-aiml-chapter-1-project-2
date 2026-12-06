"""C3: Deploy -> Patrol -> Return -> Recharge -> Redeploy loop with interval timing."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from aerosentinel_schemas import DroneInterface, GeoPoint, Observation, Route, SensorType, VerifiedAnomaly , new_id

from aerosentinel.autonomy.clock import Clock
from aerosentinel.autonomy.dock import DockSimulator
from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel.autonomy.planner import fits_battery, plan_patrol
from aerosentinel.autonomy.investigation import InvestigationController, Verifier
from aerosentinel.geosim.world import GridZones
from aerosentinel.perception.detection import Detector

DEFAULT_SENSORS = (SensorType.WATER_LEVEL, SensorType.RAINFALL, SensorType.SOIL_MOISTURE)


@dataclass
class PatrolResult:
    patrol_id: str
    route: Route
    observations: list[Observation]
    started: datetime
    finished: datetime
    investigations: list[VerifiedAnomaly] = field(default_factory=list)


class MissionScheduler:
    def __init__(self, drone: DroneInterface, clock: Clock, dock_sim: DockSimulator, zones: GridZones,
                 dock_position: GeoPoint, *, interval: timedelta = timedelta(hours=6),
                 sensors: Sequence[SensorType] = DEFAULT_SENSORS,
                 sink: Callable[[list[Observation]], None] = lambda obs: None, detector: Detector | None = None, 
                 verifier: Verifier | None = None) -> None:

        if interval <= timedelta(0):
            raise ValueError("interval must be positive")

        if not sensors:
            raise ValueError("atleast one sensor must be configured")
        
        self.drone, self.clock, self.dock_sim, self.zones = drone, clock, dock_sim, zones
        self.dock_position, self.interval, self.sensors, self.sink = dock_position, interval, sensors, sink
        self.detector, self.verifier = detector, verifier
        self._next_start = clock.now()

    def run_patrol(self) -> PatrolResult:
        # check before starting patrol
        self.clock.sleep_until(self._next_start)
        started, patrol_id = self.clock.now(), new_id("patrol")
        route = plan_patrol(self.zones.region_id, self.zones.area, self.dock_position)
        if not fits_battery(route, self.drone.battery_level()):
            raise RuntimeError("battery too low for planned route; recharge first")

        collected: list[Observation] = []
        investigations: list[VerifiedAnomaly] = []
        for wp in route.waypoints:                                   # Deploy + Patrol
            self.drone.fly_to(wp)
            obs = self.drone.capture(self.sensors, region_id=self.zones.region_id,
                                     zone_id=self.zones.zone_of(wp), patrol_id=patrol_id)

            collected += obs
            self.sink(obs)

            # disaster detection logic: trigger investigation if anomaly detected
            if self.detector and self.verifier and obs:

                for observation in obs:
                    detections = self.detector.detect(observation)

                    for detection in detections:
                        if detection.confidence > 0.5:

                            controller = InvestigationController(self.drone,self.verifier,
                                                                 dock_position=self.dock_position)

                            anomaly_id = new_id("anomaly")
                            target = detection.geo
                            zone_id = self.zones.zone_of(target)

                            try:
                                result = controller.investigate(anomaly_id, target, 
                                                                self.zones.region_id, zone_id)
                                investigations.append(result)

                            except Exception as e:
                                print(f"Investigation failed for anomaly {anomaly_id}: {e}")


        self.drone.dock()                                            # Return
        if isinstance(self.drone, MockDrone):                        # Recharge (sim only)
            self.dock_sim.recharge(self.drone)

        finished = self.clock.now()
        self._next_start = finished + self.interval
        return PatrolResult(patrol_id, route, collected, started, finished, investigations)