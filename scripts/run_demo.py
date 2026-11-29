"""Run one 2D patrol and persist its processed results for the API/dashboard."""
import argparse
import os
from datetime import datetime, timedelta, timezone

from aerosentinel.autonomy.clock import SimClock
from aerosentinel.autonomy.dock import DockSimulator
from aerosentinel.autonomy.mock_drone import MockDrone
from aerosentinel.autonomy.scheduler import MissionScheduler
from aerosentinel.geosim.world import FireWorld, FloodWorld, GridZones
from aerosentinel.intelligence.processor import ObservationProcessor
from aerosentinel.storage.repository import PostgresRepository, SQLiteRepository
from aerosentinel_schemas import BoundingBox, GeoPoint, SensorType


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("flood", "fire"), default="flood")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    start = datetime.now(timezone.utc)
    dock = GeoPoint(lat=22.5, lon=88.3)
    zones = GridZones(
        "region-001",
        BoundingBox(south=22.5, west=88.3, north=22.509, east=88.309),
    )
    center = GeoPoint(lat=22.5045, lon=88.3045)
    if args.scenario == "flood":
        world = FloodWorld(zones, center, start=start - timedelta(hours=2), seed=args.seed)
        sensors = (SensorType.WATER_LEVEL, SensorType.RAINFALL, SensorType.SOIL_MOISTURE)
    else:
        world = FireWorld(zones, center, start=start - timedelta(hours=2), seed=args.seed)
        sensors = (
            SensorType.RGB,
            SensorType.THERMAL,
            SensorType.WEATHER,
            SensorType.SOIL_MOISTURE,
            SensorType.RAINFALL,
        )

    clock = SimClock(start)
    repository = PostgresRepository() if os.getenv("DATABASE_URL") else SQLiteRepository()
    try:
        drone = MockDrone(world, clock, dock)
        result = MissionScheduler(
            drone,
            clock,
            DockSimulator(),
            zones,
            dock,
            sensors=sensors,
            sink=repository.add_observations,
        ).run_patrol()
        risk_scores, alerts = ObservationProcessor(repository).process(result.observations)

        print(
            f"{args.scenario} patrol {result.patrol_id}: {len(result.route.waypoints)} waypoints, "
            f"{len(result.observations)} observations, "
            f"{(result.finished - result.started).total_seconds() / 60:.0f} min sim time"
        )
        print(f"Processed {len(risk_scores)} zone risk score(s), {len(alerts)} alert(s).")
        for alert in alerts:
            print(f"ALERT [{alert.severity.value}] {alert.zone_id} - {alert.message}")
    finally:
        repository.close()


if __name__ == "__main__":
    main()
