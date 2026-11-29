"""D2: severity quantification."""
from __future__ import annotations

from aerosentinel_schemas import Detection, HazardType, Measurement, Observation


def measure(det: Detection, obs: Observation) -> Measurement | None:
    if det.hazard is HazardType.FLOOD and "water_level_m" in obs.readings:
        return Measurement(detection_id=det.id, metric="water_depth", value=obs.readings["water_level_m"],
                           unit="m", uncertainty=0.05)
    if det.hazard is HazardType.FIRE:
        value = obs.readings.get("affected_area_m2", obs.readings.get("fire_area_m2", 0.0))
        if value > 0:
            return Measurement(detection_id=det.id, metric="burn_area", value=value,
                               unit="m2", uncertainty=0.15)
    if det.hazard is HazardType.LANDSLIDE:
        value = obs.readings.get("affected_area_m2", obs.readings.get("landslide_area_m2", 0.0))
        if value > 0:
            return Measurement(detection_id=det.id, metric="affected_area", value=value,
                               unit="m2", uncertainty=0.20)
    if det.hazard is HazardType.STRUCTURAL_CRACK:
        value = obs.readings.get("crack_length_mm", obs.readings.get("crack_width_mm", 0.0))
        if value > 0:
            return Measurement(detection_id=det.id, metric="crack_extent", value=value,
                               unit="mm", uncertainty=0.10)
    if det.hazard is HazardType.SMOKE:
        value = obs.readings.get("smoke_density", 0.0)
        if value > 0:
            return Measurement(detection_id=det.id, metric="smoke_density", value=value,
                               unit="ppm", uncertainty=0.10)
    return None
