"""Starter configurations. All are synthetic and use the same scenario contract as saved edits."""
from aerosentinel_schemas import BoundingBox, GeoPoint, SensorType
from aerosentinel_schemas.experiments import (
    HazardDefinition,
    ScenarioDefinition,
    SensorConfiguration,
    WeatherDefinition,
    default_sensors,
)

BOUNDS = BoundingBox(south=30.223, west=78.783, north=30.226, east=78.786)
FLOOD = HazardDefinition(kind="flood", location=GeoPoint(lat=30.22455, lon=78.7845),
                         peak_depth_m=1.2, radius_m=210)
FIRE = HazardDefinition(kind="fire", location=GeoPoint(lat=30.225, lon=78.7852),
                        trigger_s=90, development_s=70, peak_intensity=0.9, radius_m=130)
STORM = WeatherDefinition(preset="storm")
DRY = WeatherDefinition(preset="dry_wind", end_wind_speed_mps=15)
OUTAGE_SENSORS = {**default_sensors(), SensorType.WATER_LEVEL: SensorConfiguration(
    noise_sd=0.03, outage_start_s=35, outage_end_s=115)}

STARTERS = (
    ScenarioDefinition(id="starter-river", name="River Flood A", bounds=BOUNDS, hazards=[FLOOD], weather=STORM,
                       description="A flood develops over 180 s and reaches 1.2 m at its centre."),
    ScenarioDefinition(id="starter-fire", name="Forest fire with changing wind", bounds=BOUNDS, hazards=[FIRE],
                       weather=DRY, description="Dry wind increases from 7 to 15 m/s over the mission."),
    ScenarioDefinition(id="starter-outage", name="Water sensor failure", bounds=BOUNDS, hazards=[FLOOD],
                       weather=STORM, sensors=OUTAGE_SENSORS, description="Water readings stop from 35 to 115 s."),
    ScenarioDefinition(id="starter-combined", name="Flood and forest fire", bounds=BOUNDS, hazards=[FLOOD, FIRE],
                       weather=DRY, description="Two separate hazards evolve on the same map."),
    ScenarioDefinition(id="starter-held-out", name="Held-out valley evaluation", bounds=BOUNDS, evaluation_only=True,
                       seed=1001, hazards=[FLOOD.model_copy(update={"trigger_s": 78, "radius_m": 180}),
                                           FIRE.model_copy(update={"trigger_s": 125})],
                       weather=STORM, description="Evaluation fixture. Exclude this scenario from training."),
)


# The Unreal level that carries the mission bridge, and its surveyed dock.
WORLD_LEVEL = "L_Gangtok"
WORLD_DOCK = GeoPoint(lat=27.3361983, lon=88.6295210)


def valley_starter(home: GeoPoint | None = None) -> ScenarioDefinition:
    """Use the connected map's WGS84 dock, or the recorded dock of the shipped level."""
    dock = home or WORLD_DOCK
    sensors = {key: SensorConfiguration(interval_s=2) for key in default_sensors()}
    sensors[SensorType.WATER_LEVEL] = SensorConfiguration(interval_s=1, noise_sd=0.03,
                                                         outage_start_s=18, outage_end_s=25)
    return ScenarioDefinition(
        id="starter-gangtok", name=f"{WORLD_LEVEL} · Dock flood", seed=42, region_id="gangtok-hills",
        description="A native-map patrol around the dock. A river flood develops after 5 seconds; the water sensor drops out at 18–25 s.",
        bounds=BoundingBox(south=dock.lat - 0.0006, west=dock.lon - 0.0006,
                           north=dock.lat + 0.0006, east=dock.lon + 0.0006),
        hazards=[HazardDefinition(kind="flood", location=GeoPoint(lat=dock.lat, lon=dock.lon), trigger_s=5,
                                  development_s=10, peak_s=40, recession_s=20, peak_depth_m=1.2, radius_m=140)],
        sensors=sensors, duration_s=75, speed_multiplier=2,
    )
