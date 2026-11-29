from datetime import datetime, timezone

import pytest
from aerosentinel.autonomy.clock import SimClock
from aerosentinel.autonomy.dock import DockSimulator
from aerosentinel.autonomy.investigation import InvestigationController, State
from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel.autonomy.planner import plan_patrol
from aerosentinel.geosim.world import FloodWorld, GridZones
from aerosentinel_schemas import BoundingBox, DroneError, GeoPoint

DOCK = GeoPoint(lat=22.5, lon=88.3)
AREA = BoundingBox(south=22.5, west=88.3, north=22.51, east=88.31)


def _drone(battery_pct: float = 100.0) -> MockDrone:
    zones = GridZones("region-001", AREA)
    world = FloodWorld(zones, GeoPoint(lat=22.505, lon=88.305), datetime.now(timezone.utc))
    return MockDrone(world, SimClock(datetime.now(timezone.utc)), DOCK, battery_pct=battery_pct)


def test_planner_rejects_non_positive_flight_parameters():
    with pytest.raises(ValueError, match="parameters"):
        plan_patrol("region-001", AREA, DOCK, speed_mps=0)


def test_dock_rejects_non_positive_charge_rate():
    with pytest.raises(ValueError, match="charge_pct_per_min"):
        DockSimulator(charge_pct_per_min=0)


def test_investigation_docks_when_battery_cannot_cover_route_and_reserve():
    drone = _drone(battery_pct=10.0)
    controller = InvestigationController(drone, lambda _: (True, 1.0, None))

    with pytest.raises(DroneError, match="including reserve"):
        controller.investigate("anomaly-1", DOCK, "region-001", "region-001/z-1")

    assert drone.get_state().mode == "docked"
    assert controller.state is State.PATROL


def test_investigation_resets_state_when_verification_fails():
    drone = _drone()

    def fail_verification(_):
        raise RuntimeError("verification failed")

    controller = InvestigationController(drone, fail_verification)
    with pytest.raises(RuntimeError, match="verification failed"):
        controller.investigate("anomaly-1", DOCK, "region-001", "region-001/z-1")

    assert controller.state is State.PATROL
