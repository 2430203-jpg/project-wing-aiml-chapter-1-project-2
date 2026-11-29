"""D2: severity quantification."""
from __future__ import annotations

import math

from aerosentinel_schemas import Detection, HazardType, Measurement, Observation


def measure(det: Detection, obs: Observation) -> Measurement | None:
    specs = {
        HazardType.FLOOD: (("water_level_m", "water_depth_m"), "water_depth", "m", 0.05, False),
        HazardType.FIRE: (("affected_area_m2", "fire_area_m2", "burn_area_m2"),
                          "burn_area", "m2", 0.15, True),
        HazardType.LANDSLIDE: (("affected_area_m2", "landslide_area_m2"),
                               "affected_area", "m2", 0.20, True),
        HazardType.STRUCTURAL_CRACK: (("crack_length_mm", "crack_width_mm"),
                                      "crack_extent", "mm", 0.10, True),
        HazardType.SMOKE: (("smoke_density",), "smoke_density", "ppm", 0.10, True),
    }
    keys, metric, unit, uncertainty, must_be_positive = specs[det.hazard]
    value = next(
        (
            obs.readings[key]
            for key in keys
            if key in obs.readings
            and math.isfinite(obs.readings[key])
            and (obs.readings[key] > 0 if must_be_positive else obs.readings[key] >= 0)
        ),
        None,
    )
    if value is None:
        return None
    return Measurement(
        detection_id=det.id,
        metric=metric,
        value=value,
        unit=unit,
        uncertainty=uncertainty,
    )
