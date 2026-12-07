"""Maintain historical D3 statistical anomaly results."""

from collections import defaultdict
from copy import deepcopy
from threading import RLock

from aerosentinel_schemas import Observation


class AnomalyHistory:

    def __init__(self, max_samples=500):

        if max_samples < 1:
            raise ValueError("max_samples must be positive")

        self.max_samples = max_samples
        self.history = defaultdict(list)
        self.lock = RLock()

    # Store anomaly results for each observation and hazard
    def add(self, observation: Observation, results, model_version):

        with self.lock:

            for hazard, result in results.items():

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
                    "result": deepcopy(result)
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

                # Maintain chronological ordering
                records.sort(
                    key=lambda item: item["timestamp"]
                )

                # Limit the number of stored observations
                if len(records) > self.max_samples:
                    del records[:-self.max_samples]

    # Retrieve anomaly history for a specific hazard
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
            return deepcopy(
                self.history.get(key, [])
            )

    # Retrieve only observations classified as anomalies
    def get_anomalies(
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
            record for record in records
            if record["result"]["is_anomaly"]
        ]
    # Retrieve image anomaly records with optional filters
    def get_records(
        self,
        region_id,
        zone_id=None,
        patrol_id=None,
        hazard=None,
        model_version=None,
        anomalies_only=False,
        limit=100
    ):

        if limit < 1:
            raise ValueError("limit must be positive")

        records = []

        with self.lock:

            for key, history in self.history.items():

                (
                    stored_region,
                    stored_zone,
                    stored_patrol,
                    stored_hazard,
                    stored_version
                ) = key

                if stored_region != region_id:
                    continue

                if zone_id is not None and stored_zone != zone_id:
                    continue

                if patrol_id is not None and stored_patrol != patrol_id:
                    continue

                if hazard is not None and stored_hazard != hazard:
                    continue

                if model_version is not None and stored_version != model_version:
                    continue

                for record in history:

                    if anomalies_only and not record["result"]["is_anomaly"]:
                        continue

                    records.append(record)

            # Return the most recent records first
            records.sort(
                key=lambda record: record["timestamp"],
                reverse=True
            )

            return deepcopy(records[:limit])
    # Clear stored anomaly history
    def clear(self):

        with self.lock:
            self.history.clear()