"""Repository interface (A2). Modules depend on this Protocol, never on SQL.

`InMemoryRepository` is the default for tests and for the lightweight sim.
`PostgresRepository` is the PostgreSQL/PostGIS/TimescaleDB implementation.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict
from typing import Protocol

from aerosentinel_schemas import Alert, Observation, RiskScore


class Repository(Protocol):
    def add_observations(self, obs: list[Observation]) -> None: ...
    def observations(self, zone_id: str, *, sensor: str | None = None) -> list[Observation]: ...
    def add_risk(self, risk: RiskScore) -> None: ...
    def latest_risk(self, region_id: str) -> list[RiskScore]: ...
    def upsert_alert(self, alert: Alert) -> None: ...
    def open_alert_by_key(self, dedupe_key: str) -> Alert | None: ...
    def alerts(self, region_id: str) -> list[Alert]: ...


class InMemoryRepository:
    def __init__(self) -> None:
        self._obs: dict[str, list[Observation]] = defaultdict(list)
        self._risk: dict[tuple[str, str], RiskScore] = {}
        self._alerts: dict[str, Alert] = {}

    def add_observations(self, obs: list[Observation]) -> None:
        for o in obs:
            self._obs[o.zone_id].append(o)

    def observations(self, zone_id: str, *, sensor: str | None = None) -> list[Observation]:
        rows = sorted(self._obs[zone_id], key=lambda o: o.timestamp)
        return [o for o in rows if sensor is None or o.sensor == sensor]

    def add_risk(self, risk: RiskScore) -> None:
        self._risk[(risk.zone_id, risk.hazard)] = risk

    def latest_risk(self, region_id: str) -> list[RiskScore]:
        return [r for r in self._risk.values() if r.region_id == region_id]

    def upsert_alert(self, alert: Alert) -> None:
        self._alerts[alert.id] = alert

    def open_alert_by_key(self, dedupe_key: str) -> Alert | None:
        for a in self._alerts.values():
            if a.dedupe_key == dedupe_key and a.status != "resolved":
                return a
        return None

    def alerts(self, region_id: str) -> list[Alert]:
        return [a for a in self._alerts.values() if a.region_id == region_id]


class PostgresRepository:
    """Synchronous psycopg repository for FastAPI services and batch jobs."""

    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or os.getenv(
            "DATABASE_URL",
            "postgresql://postgres:aerosentinel@localhost:5432/aerosentinel",
        )

    def _connect(self):
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("Install the aerosentinel package dependencies to use PostgreSQL") from exc
        return psycopg.connect(self.database_url)

    def add_observations(self, obs: list[Observation]) -> None:
        if not obs:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO observations
                      (id, region_id, zone_id, patrol_id, sensor, ts, position, image_uri, readings)
                    VALUES
                      (%s, %s, %s, %s, %s, %s,
                       ST_SetSRID(ST_MakePoint(%s, %s, %s), 4326)::geography,
                       %s, %s)
                    ON CONFLICT (id, ts) DO UPDATE SET
                      region_id = EXCLUDED.region_id,
                      zone_id = EXCLUDED.zone_id,
                      patrol_id = EXCLUDED.patrol_id,
                      sensor = EXCLUDED.sensor,
                      position = EXCLUDED.position,
                      image_uri = EXCLUDED.image_uri,
                      readings = EXCLUDED.readings
                    """,
                    [
                        (
                            o.id,
                            o.region_id,
                            o.zone_id,
                            o.patrol_id,
                            o.sensor.value,
                            o.timestamp,
                            o.position.lon,
                            o.position.lat,
                            o.position.alt_m,
                            o.image_uri,
                            json.dumps(o.readings),
                        )
                        for o in obs
                    ],
                )

    def observations(self, zone_id: str, *, sensor: str | None = None) -> list[Observation]:
        where = "zone_id = %s"
        params: list[object] = [zone_id]
        if sensor is not None:
            where += " AND sensor = %s"
            params.append(sensor)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    SELECT id, region_id, zone_id, patrol_id, sensor, ts,
                           ST_Y(position::geometry), ST_X(position::geometry),
                           ST_Z(position::geometry), image_uri, readings
                    FROM observations
                    WHERE {where}
                    ORDER BY ts
                    """,
                    params,
                )
                rows = cur.fetchall()
        return [
            Observation.model_validate({
                "id": row[0],
                "region_id": row[1],
                "zone_id": row[2],
                "patrol_id": row[3],
                "sensor": row[4],
                "timestamp": row[5],
                "position": {"lat": row[6], "lon": row[7], "alt_m": row[8] or 0.0},
                "image_uri": row[9],
                "readings": row[10] or {},
            })
            for row in rows
        ]

    def add_risk(self, risk: RiskScore) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO risk_scores (zone_id, hazard, ts, payload)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (zone_id, hazard, ts) DO UPDATE SET payload = EXCLUDED.payload
                    """,
                    (risk.zone_id, risk.hazard.value, risk.timestamp, risk.model_dump_json()),
                )

    def latest_risk(self, region_id: str) -> list[RiskScore]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT DISTINCT ON (zone_id, hazard) payload
                    FROM risk_scores
                    WHERE payload->>'region_id' = %s
                    ORDER BY zone_id, hazard, ts DESC
                    """,
                    (region_id,),
                )
                rows = cur.fetchall()
        return [
            RiskScore.model_validate(row[0] if isinstance(row[0], dict) else json.loads(row[0]))
            for row in rows
        ]

    def upsert_alert(self, alert: Alert) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO alerts (id, dedupe_key, status, updated_at, payload)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                      dedupe_key = EXCLUDED.dedupe_key,
                      status = EXCLUDED.status,
                      updated_at = EXCLUDED.updated_at,
                      payload = EXCLUDED.payload
                    """,
                    (
                        alert.id,
                        alert.dedupe_key,
                        alert.status.value,
                        alert.updated_at,
                        alert.model_dump_json(),
                    ),
                )

    def open_alert_by_key(self, dedupe_key: str) -> Alert | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT payload FROM alerts
                    WHERE dedupe_key = %s AND status != 'resolved'
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (dedupe_key,),
                )
                row = cur.fetchone()
        if not row:
            return None
        payload = row[0] if isinstance(row[0], dict) else json.loads(row[0])
        return Alert.model_validate(payload)

    def alerts(self, region_id: str) -> list[Alert]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT payload FROM alerts WHERE payload->>'region_id' = %s ORDER BY updated_at DESC",
                    (region_id,),
                )
                rows = cur.fetchall()
        return [
            Alert.model_validate(row[0] if isinstance(row[0], dict) else json.loads(row[0]))
            for row in rows
        ]
