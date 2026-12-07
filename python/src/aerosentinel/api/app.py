"""A4: FastAPI service. Run with ``uvicorn aerosentinel.api.app:app``."""
from __future__ import annotations

import os
import secrets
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
from aerosentinel_schemas.experiments import MissionPlan
from fastapi import FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from aerosentinel.intelligence.image_anomaly import ImageAnomalyDetector
from aerosentinel.intelligence.mission_models import MissionModels, StoredImageDetector
from aerosentinel.api.experiments import ExperimentService, install_experiments
from aerosentinel.api.monitoring import (
    VALLEY_REGION,
    VALLEY_ZONES,
    AreaForecast,
    MonitoringRegion,
    forecast_coverage,
    measured_valley_rain,
    monitoring_regions,
)
from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.intelligence.mission_models import MissionModels, StoredImageDetector
from aerosentinel.intelligence.processor import ObservationProcessor
from aerosentinel.intelligence.trend import detect_zone_anomalies
from aerosentinel.storage.experiments import ExperimentJournal
from aerosentinel.storage.image_store import ImageStoreError, create_image_store_from_env
from aerosentinel.storage.repository import PostgresRepository, Repository, SQLiteRepository

MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}

API_KEY_HEADER = "x-api-key"
OPEN_PATHS = {"/health", "/docs", "/redoc", "/openapi.json"}


def _key_matches(expected: str, supplied: str | None) -> bool:
    return supplied is not None and secrets.compare_digest(supplied.encode(), expected.encode())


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
    experiment_path = os.getenv("AEROSENTINEL_EXPERIMENT_DB_PATH") or (
        repository.database_path if isinstance(repository, SQLiteRepository) else
        ":memory:" if repo is not None else os.path.expanduser("~/.aerosentinel/experiments.sqlite3")
    )
    images = create_image_store_from_env()
    service = ExperimentService(ExperimentJournal(experiment_path), images)
    app = FastAPI(title="AeroSentinel API", version=SCHEMA_VERSION, lifespan=service.lifespan)
    install_experiments(app, service)
    app.state.repo = repository
    app.state.valley_weather_patrol = None
    app.state.alert_stream = AlertStream()
    app.state.image_store = images
    ingest_detector = os.getenv("AEROSENTINEL_INGEST_DETECTOR", "threshold")
    # Configure optional D3 statistical anomaly detection
    d3_enabled = os.getenv("AEROSENTINEL_D3_ENABLED", "false").lower()

    if d3_enabled not in {"true", "false"}:
        raise ValueError("AEROSENTINEL_D3_ENABLED must be true or false")

    anomaly_detector = None

    if d3_enabled == "true":

        if ingest_detector != "yolo":
            raise ValueError("D3 requires YOLO image detection")

        model_dir = os.getenv(
            "AEROSENTINEL_D3_MODEL_DIR",
            "models/D3"
        )

        anomaly_detector = ImageAnomalyDetector(model_dir)
    if ingest_detector == "yolo":
        models = MissionModels(MissionPlan(detector="yolo"), has_images=True)
        app.state.processor = ObservationProcessor(
            repository, detector=StoredImageDetector(models.detector, app.state.image_store), images=app.state.image_store,anomaly_detector=anomaly_detector
        )
    elif ingest_detector == "threshold":
        app.state.processor = ObservationProcessor(repository)
    else:
        raise ValueError("AEROSENTINEL_INGEST_DETECTOR must be threshold or yolo")

    api_key = os.getenv("AEROSENTINEL_API_KEY")
    if api_key:
        @app.middleware("http")
        async def require_api_key(request: Request, call_next):
            if request.method == "OPTIONS" or request.url.path in OPEN_PATHS:
                return await call_next(request)
            if not _key_matches(api_key, request.headers.get(API_KEY_HEADER)):
                return JSONResponse({"detail": "Invalid or missing API key"}, status_code=401)
            return await call_next(request)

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

    def require_region(region_id: str) -> None:
        if region_id != VALLEY_REGION and region_id not in repository.regions():
            raise HTTPException(status_code=404, detail="Region not found")

    @app.get("/monitoring-areas", response_model=list[MonitoringRegion])
    def area_directory() -> list[MonitoringRegion]:
        return monitoring_regions(repository)

    @app.get("/regions/{region_id}/forecast-coverage", response_model=list[AreaForecast])
    def area_forecasts(region_id: str) -> list[AreaForecast]:
        require_region(region_id)
        return forecast_coverage(repository, region_id, app.state.valley_weather_patrol)

    @app.get("/regions/{region_id}")
    def region(region_id: str) -> dict[str, Any]:
        require_region(region_id)
        zones = repository.zones(region_id)
        if region_id == VALLEY_REGION:
            zones = list(dict.fromkeys([*VALLEY_ZONES, *zones]))
        return {"region_id": region_id, "zones": zones}

    @app.get("/regions/{region_id}/alerts", response_model=list[Alert])
    def alerts(
        region_id: str,
        zone_id: str | None = None,
        status: AlertStatus | None = None,
    ) -> list[Alert]:
        require_region(region_id)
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
        require_region(region_id)
        if region_id == VALLEY_REGION and hazard == HazardType.LANDSLIDE:
            return [
                score for area in area_forecasts(region_id) for score in area.forecasts
                if score.hazard == hazard and (zone_id is None or score.zone_id == zone_id)
            ]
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
        require_region(region_id)
        declared = region_id == VALLEY_REGION and zone_id in VALLEY_ZONES
        if zone_id is not None and not declared and zone_id not in repository.zones(region_id):
            raise HTTPException(status_code=404, detail="Zone not found in region")
        return repository.observations_for_region(
            region_id, zone_id=zone_id, sensor=sensor, limit=limit,
        )

    @app.get("/regions/{region_id}/anomalies", response_model=list[AnomalyEvent])
    def anomalies(region_id: str, zone_id: str | None = None) -> list[AnomalyEvent]:
        require_region(region_id)
        history = repository.observations_for_region(
            region_id, zone_id=zone_id, limit=1000,
        )
        return [
            event for event in detect_zone_anomalies(history)
            if zone_id is None or event.zone_id == zone_id
        ]
    # Retrieve D3 statistical image anomaly results
    @app.get("/regions/{region_id}/image-anomalies")
    def image_anomalies(
        region_id: str,
        zone_id: str | None = None,
        patrol_id: str | None = None,
        hazard: HazardType | None = None,
        model_version: str | None = None,
        anomalies_only: bool = False,
        limit: int = Query(default=100, ge=1, le=1000),
    ) -> list[dict[str, Any]]:

        require_region(region_id)

        return app.state.processor.anomaly_history.get_records(
            region_id=region_id,
            zone_id=zone_id,
            patrol_id=patrol_id,
            hazard=hazard.value if hazard is not None else None,
            model_version=model_version,
            anomalies_only=anomalies_only,
            limit=limit
        )
    # Retrieve D3 temporal image analysis
    @app.get("/regions/{region_id}/image-temporal")
    def image_temporal(
        region_id: str,
        zone_id: str,
        patrol_id: str,
        hazard: HazardType,
        model_version: str | None = None,
        max_distance_m: float = Query(default=5.0, ge=0, le=100),
        max_altitude_difference_m: float = Query(default=2.0, ge=0, le=50),
    ) -> dict[str, Any]:

        require_region(region_id)

        if zone_id not in repository.zones(region_id):
            raise HTTPException(
                status_code=404,
                detail="Zone not found in region"
            )

        processor = app.state.processor

        if hazard.value not in {
            "fire",
            "smoke",
            "landslide",
            "structural_crack"
        }:

            raise HTTPException(
                status_code=400,
                detail="Unsupported image hazard"
            )

        if model_version is None:

            model_version = processor.detector.version

        try:

            return processor.analyse_temporal_history(
                region_id=region_id,
                zone_id=zone_id,
                patrol_id=patrol_id,
                hazard=hazard.value,
                model_version=model_version,
                max_distance_m=max_distance_m,
                max_altitude_difference_m=max_altitude_difference_m
            )

        except ValueError as exc:

            raise HTTPException(
                status_code=422,
                detail=str(exc)
            ) from exc
    @app.post("/observations")
    async def ingest(rows: list[Any]) -> dict[str, Any]:
        report = ingest_observations(rows, repository)
        for observation in reversed(report.observations):
            if measured_valley_rain(observation) is not None:
                app.state.valley_weather_patrol = observation.patrol_id
                break
        inference_errors = []
        risks, alerts = app.state.processor.process(report.observations, inference_errors=inference_errors)
        for alert in alerts:
            await app.state.alert_stream.publish(alert)
        return {
            "accepted": report.accepted,
            "rejected": report.rejected,
            "risk_scores": len(risks),
            "alerts": len(alerts),
            "inference_errors": inference_errors,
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
        if api_key and not _key_matches(
            api_key,
            websocket.headers.get(API_KEY_HEADER) or websocket.query_params.get("api_key"),
        ):
            await websocket.close(code=1008)
            return

        await app.state.alert_stream.connect(websocket, region_id)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            app.state.alert_stream.disconnect(websocket)

    return app


app = create_app()
