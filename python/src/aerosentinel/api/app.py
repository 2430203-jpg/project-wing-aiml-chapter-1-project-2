"""A4: FastAPI service. Run with ``uvicorn aerosentinel.api.app:app``."""
from __future__ import annotations

import os
from typing import Any

from aerosentinel_schemas import (
    SCHEMA_VERSION,
    Alert,
    AlertStatus,
    AnomalyEvent,
    HazardType,
    Observation,
    RiskScore,
    SensorType,
    utcnow,
)
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect

from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.intelligence.processor import ObservationProcessor
from aerosentinel.intelligence.trend import detect_zone_anomalies
from aerosentinel.storage.image_store import ImageStoreError, create_image_store_from_env
from aerosentinel.storage.repository import PostgresRepository, Repository, SQLiteRepository

MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


class AlertStream:
    def __init__(self) -> None:
        self._connections: dict[WebSocket, str | None] = {}

    async def connect(self, websocket: WebSocket, region_id: str | None = None) -> None:
        await websocket.accept()
        self._connections[websocket] = region_id

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.pop(websocket, None)

    async def publish(self, alert: Alert) -> None:
        payload = alert.model_dump(mode="json")
        stale: list[WebSocket] = []
        for websocket, region_id in tuple(self._connections.items()):
            if region_id is not None and region_id != alert.region_id:
                continue
            try:
                await websocket.send_json(payload)
            except (WebSocketDisconnect, RuntimeError):
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(websocket)


def create_app(repo: Repository | None = None) -> FastAPI:
    if repo is not None:
        repository = repo
    elif os.getenv("DATABASE_URL"):
        repository = PostgresRepository()
    else:
        repository = SQLiteRepository()
    app = FastAPI(title="AeroSentinel API", version=SCHEMA_VERSION)
    app.state.repo = repository
    app.state.alert_stream = AlertStream()
    app.state.processor = ObservationProcessor(repository)
    app.state.image_store = create_image_store_from_env()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "schema_version": SCHEMA_VERSION}

    @app.put("/media/{image_key}")
    async def upload_image(image_key: str, request: Request) -> dict[str, Any]:
        content_type = request.headers.get("content-type", "").split(";", maxsplit=1)[0].lower()
        if content_type not in ALLOWED_IMAGE_TYPES:
            raise HTTPException(status_code=415, detail="Only JPEG, PNG, and WebP images are supported")
        raw_length = request.headers.get("content-length")
        if raw_length is not None:
            try:
                content_length = int(raw_length)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid Content-Length") from exc
            if content_length < 0:
                raise HTTPException(status_code=400, detail="Invalid Content-Length")
            if content_length > MAX_IMAGE_SIZE_BYTES:
                raise HTTPException(status_code=413, detail="Image exceeds the 10 MiB upload limit")

        payload = bytearray()
        async for chunk in request.stream():
            if len(payload) + len(chunk) > MAX_IMAGE_SIZE_BYTES:
                raise HTTPException(status_code=413, detail="Image exceeds the 10 MiB upload limit")
            payload.extend(chunk)
        if not payload:
            raise HTTPException(status_code=400, detail="Image body must not be empty")
        try:
            app.state.image_store.put(image_key, bytes(payload), content_type)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ImageStoreError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"image_uri": f"/media/{image_key}", "size_bytes": len(payload)}

    @app.get("/media/{image_key}")
    def get_image(image_key: str) -> Response:
        try:
            content, content_type = app.state.image_store.get(image_key)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Image not found") from exc
        except ImageStoreError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return Response(content=content, media_type=content_type)

    @app.get("/regions", response_model=list[str])
    def regions() -> list[str]:
        return repository.regions()

    @app.get("/regions/{region_id}")
    def region(region_id: str) -> dict[str, Any]:
        if region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")
        return {"region_id": region_id, "zones": repository.zones(region_id)}

    @app.get("/regions/{region_id}/alerts", response_model=list[Alert])
    def alerts(
        region_id: str,
        zone_id: str | None = None,
        status: AlertStatus | None = None,
    ) -> list[Alert]:
        if region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")
        rows = repository.alerts(region_id)
        return [
            alert for alert in rows
            if (zone_id is None or alert.zone_id == zone_id)
            and (status is None or alert.status == status)
        ]

    @app.get("/regions/{region_id}/risk", response_model=list[RiskScore])
    def risk(
        region_id: str,
        zone_id: str | None = None,
        hazard: HazardType | None = None,
    ) -> list[RiskScore]:
        if region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")
        rows = repository.latest_risk(region_id)
        return [
            score for score in rows
            if (zone_id is None or score.zone_id == zone_id)
            and (hazard is None or score.hazard == hazard)
        ]

    @app.get("/regions/{region_id}/observations", response_model=list[Observation])
    def observations(
        region_id: str,
        zone_id: str | None = None,
        sensor: SensorType | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[Observation]:
        if region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")
        if zone_id is not None and zone_id not in repository.zones(region_id):
            raise HTTPException(status_code=404, detail="Zone not found in region")
        return repository.observations_for_region(
            region_id, zone_id=zone_id, sensor=sensor, limit=limit,
        )

    @app.get("/regions/{region_id}/anomalies", response_model=list[AnomalyEvent])
    def anomalies(region_id: str, zone_id: str | None = None) -> list[AnomalyEvent]:
        if region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")
        history = repository.observations_for_region(
            region_id, zone_id=zone_id, limit=1000,
        )
        return [
            event for event in detect_zone_anomalies(history)
            if zone_id is None or event.zone_id == zone_id
        ]

    @app.post("/observations")
    async def ingest(rows: list[Any]) -> dict[str, Any]:
        report = ingest_observations(rows, repository)
        risks, alerts = app.state.processor.process(report.observations)
        for alert in alerts:
            await app.state.alert_stream.publish(alert)
        return {
            "accepted": report.accepted,
            "rejected": report.rejected,
            "risk_scores": len(risks),
            "alerts": len(alerts),
        }

    @app.post("/alerts", response_model=Alert)
    async def publish_alert(alert: Alert) -> Alert:
        repository.upsert_alert(alert)
        await app.state.alert_stream.publish(alert)
        return alert

    @app.post("/alerts/{alert_id}/acknowledge", response_model=Alert)
    async def acknowledge(alert_id: str, region_id: str = Query(...)) -> Alert:
        alert = next(
            (item for item in repository.alerts(region_id) if item.id == alert_id),
            None,
        )
        if alert is None:
            raise HTTPException(status_code=404, detail="Alert not found")
        if alert.status == AlertStatus.RESOLVED:
            raise HTTPException(status_code=409, detail="Resolved alerts cannot be acknowledged")
        if alert.status == AlertStatus.ACKNOWLEDGED:
            return alert
        updated = alert.model_copy(
            update={"status": AlertStatus.ACKNOWLEDGED, "updated_at": utcnow()}
        )
        repository.upsert_alert(updated)
        await app.state.alert_stream.publish(updated)
        return updated

    @app.websocket("/ws/alerts")
    async def ws_alerts(
        websocket: WebSocket,
        region_id: str | None = None,
    ) -> None:
        await app.state.alert_stream.connect(websocket, region_id)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            app.state.alert_stream.disconnect(websocket)

    return app


app = create_app()
