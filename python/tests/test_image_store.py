
import pytest
from aerosentinel.api.app import create_app
from aerosentinel.storage.image_store import LocalImageStore, MinioImageStore
from aerosentinel.storage.repository import InMemoryRepository
from fastapi.testclient import TestClient

_PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def test_local_image_store_round_trip(tmp_path):
    store = LocalImageStore(tmp_path)
    store.put("obs-123.png", _PNG_HEADER + b"frame", "image/png")

    assert store.get("obs-123.png") == (_PNG_HEADER + b"frame", "image/png")


def test_media_api_upload_and_retrieve(tmp_path):
    app = create_app(InMemoryRepository())
    app.state.image_store = LocalImageStore(tmp_path)
    with TestClient(app) as client:
        uploaded = client.put(
            "/media/obs-123.png",
            content=_PNG_HEADER + b"frame",
            headers={"content-type": "image/png"},
        )
        retrieved = client.get("/media/obs-123.png")
        missing = client.get("/media/missing.png")

    assert uploaded.status_code == 200
    assert uploaded.json() == {"image_uri": "/media/obs-123.png", "size_bytes": 13}
    assert retrieved.content == _PNG_HEADER + b"frame"
    assert retrieved.headers["content-type"] == "image/png"
    assert missing.status_code == 404


def test_media_api_rejects_unsupported_content_type(tmp_path):
    app = create_app(InMemoryRepository())
    app.state.image_store = LocalImageStore(tmp_path)
    with TestClient(app) as client:
        response = client.put(
            "/media/obs-123.png",
            content=b"not an image",
            headers={"content-type": "text/plain"},
        )

    assert response.status_code == 415


def test_media_api_rejects_mismatched_image_bytes(tmp_path):
    app = create_app(InMemoryRepository())
    app.state.image_store = LocalImageStore(tmp_path)
    with TestClient(app) as client:
        response = client.put(
            "/media/obs-123.png",
            content=b"not a PNG",
            headers={"content-type": "image/png"},
        )

    assert response.status_code == 400


def test_minio_image_store_creates_bucket_and_round_trips_image():
    pytest.importorskip("minio")

    class Response:
        def __init__(self, content):
            self.content = content
            self.closed = False
            self.released = False

        def read(self):
            return self.content

        def close(self):
            self.closed = True

        def release_conn(self):
            self.released = True

    class Client:
        def __init__(self):
            self.bucket_created = False
            self.objects = {}
            self.response = None

        def bucket_exists(self, bucket_name):
            return self.bucket_created

        def make_bucket(self, bucket_name):
            self.bucket_created = True

        def put_object(self, bucket_name, object_name, data, *, length, content_type):
            self.objects[object_name] = (data.read(), content_type)

        def get_object(self, bucket_name, object_name):
            self.response = Response(self.objects[object_name][0])
            return self.response

    client = Client()
    store = MinioImageStore("objects:9000", "key", "secret", "aerosentinel-images", client=client)
    image = _PNG_HEADER + b"frame"
    store.put("obs-123.png", image, "image/png")

    assert client.bucket_created
    assert client.objects["obs-123.png"] == (image, "image/png")
    assert store.get("obs-123.png") == (image, "image/png")
    assert client.response.closed and client.response.released
