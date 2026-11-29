"""A4: FastAPI service. Run: uvicorn aerosentinel.api.app:app --reload  (OpenAPI at /docs)."""
from __future__ import annotations

from aerosentinel_schemas import SCHEMA_VERSION, Alert, AlertStatus, Observation, RiskScore
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect

from aerosentinel.ingestion.pipeline import ingest_observations
from aerosentinel.storage.repository import InMemoryRepository, Repository


class AlertStream:
    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def publish(self, alert: Alert) -> None:
        payload = alert.model_dump(mode="json")
        stale: list[WebSocket] = []
        for websocket in tuple(self._connections):
            try:
                await websocket.send_json(payload)
            except (WebSocketDisconnect, RuntimeError):
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(websocket)


def create_app(repo: Repository | None = None) -> FastAPI:
    repo = repo or InMemoryRepository()
    app = FastAPI(title="AeroSentinel API", version=SCHEMA_VERSION)
    app.state.repo = repo
    app.state.alert_stream = AlertStream()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "schema_version": SCHEMA_VERSION}

    @app.get("/regions/{region_id}/alerts", response_model=list[Alert])
    def alerts(region_id: str):
        return repo.alerts(region_id)

    @app.get("/regions/{region_id}/risk", response_model=list[RiskScore])
    def risk(region_id: str):
        return repo.latest_risk(region_id)

    @app.get("/regions/{region_id}/observations", response_model=list[Observation])
    def observations(
        region_id: str,
        zone_id: str = Query(...),
        sensor: str | None = None,
    ):
        del region_id
        return repo.observations(zone_id, sensor=sensor)

    @app.post("/observations", response_model=dict)
    def ingest(rows: list[dict]):
        report = ingest_observations(rows, repo)
        return {"accepted": report.accepted, "rejected": report.rejected}

    @app.post("/alerts/{alert_id}/acknowledge", response_model=Alert)
    async def acknowledge(alert_id: str, region_id: str = Query(...)):
        matches = [a for a in repo.alerts(region_id) if a.id == alert_id]
        if not matches:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Alert not found")
        alert = matches[0].model_copy(update={"status": AlertStatus.ACKNOWLEDGED})
        repo.upsert_alert(alert)
        await app.state.alert_stream.publish(alert)
        return alert

    @app.websocket("/ws/alerts")
    async def ws_alerts(ws: WebSocket):
        await app.state.alert_stream.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            app.state.alert_stream.disconnect(ws)

    return app


app = create_app()
