"""Maintain historical D2 image measurements for D3 analysis."""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from threading import RLock

from aerosentinel_schemas import Observation


class MeasurementHistory:

    def __init__(self, max_samples=500):

        if max_samples < 1:
            raise ValueError("max_samples must be positive")

        self.max_samples = max_samples
        self.history = defaultdict(list)
        self.lock = RLock()

    # Store hazard-wise measurements with observation metadata
    def add(self, observation: Observation, measurements, model_version):

        with self.lock:

            for hazard, features in measurements.items():

                key = (
                    observation.region_id,
                    observation.zone_id,
                    observation.patrol_id,
                    hazard,
                    model_version
                )

                record = {
                    "observation_id": observation.id,
                    "region_id": observation.region_id,
                    "zone_id": observation.zone_id,
                    "patrol_id": observation.patrol_id,
                    "timestamp": observation.timestamp,
                    "latitude": observation.position.lat,
                    "longitude": observation.position.lon,
                    "altitude_m": observation.position.alt_m,
                    "hazard_type": hazard,
                    "model_version": model_version,
                    "features": deepcopy(features)
                }

                records = self.history[key]

                # Prevent duplicate observation records
                records[:] = [
                    item for item in records
                    if not (
                        item["observation_id"] == observation.id
                        and item["timestamp"] == observation.timestamp
                    )
                ]

                records.append(record)

                # Maintain chronological order
                records.sort(key=lambda item: item["timestamp"])

                # Retain only the most recent measurements
                if len(records) > self.max_samples:
                    del records[:-self.max_samples]

    # Retrieve historical measurements for a specific hazard
    def get_history(
        self,
        region_id,
        zone_id,
        patrol_id,
        hazard,
        model_version
    ):

        key = (
            region_id,
            zone_id,
            patrol_id,
            hazard,
            model_version
        )

        with self.lock:
            return deepcopy(self.history.get(key, []))

    # Retrieve coverage values for temporal anomaly detection
    def get_coverage_series(
        self,
        region_id,
        zone_id,
        patrol_id,
        hazard,
        model_version
    ):

        records = self.get_history(
            region_id,
            zone_id,
            patrol_id,
            hazard,
            model_version
        )

        return [
            record["features"]["coverage_percentage"]
            for record in records
        ]

    # Clear measurement history
    def clear(self):

        with self.lock:
            self.history.clear()