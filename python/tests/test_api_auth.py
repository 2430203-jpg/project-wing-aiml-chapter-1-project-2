import pytest
from aerosentinel.api.app import create_app
from aerosentinel.storage.repository import InMemoryRepository
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


@pytest.fixture
def make_client(monkeypatch, tmp_path):
    monkeypatch.delenv("OBJECT_STORE_URL", raising=False)
    monkeypatch.setenv("AEROSENTINEL_MEDIA_DIR", str(tmp_path))

    def _make(api_key=None):
        if api_key is None:
            monkeypatch.delenv("AEROSENTINEL_API_KEY", raising=False)
        else:
            monkeypatch.setenv("AEROSENTINEL_API_KEY", api_key)
        return TestClient(create_app(InMemoryRepository()))

    return _make


def test_open_when_no_key_configured(make_client):
    assert make_client().get("/regions").status_code == 200


def test_health_stays_open(make_client):
    assert make_client("secret").get("/health").status_code == 200


def test_missing_key_rejected(make_client):
    assert make_client("secret").get("/regions").status_code == 401


def test_wrong_key_rejected(make_client):
    response = make_client("secret").get("/regions", headers={"X-API-Key": "nope"})
    assert response.status_code == 401


def test_correct_key_accepted(make_client):
    response = make_client("secret").get("/regions", headers={"X-API-Key": "secret"})
    assert response.status_code == 200


def test_write_endpoint_protected(make_client):
    assert make_client("secret").post("/observations", json=[]).status_code == 401


def test_websocket_requires_key(make_client):
    client = make_client("secret")
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws/alerts"):
            pass
    with client.websocket_connect("/ws/alerts?api_key=secret"):
        pass