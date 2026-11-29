"""Local and MinIO image storage for captured sensor frames."""
from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

_IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
_IMAGE_KEY = re.compile(r"^[A-Za-z0-9_-]{1,120}\.(?:jpg|jpeg|png|webp)$")


class ImageStoreError(RuntimeError):
    """Raised when an image store cannot persist or retrieve an image."""


class ImageStore(Protocol):
    def put(self, image_key: str, data: bytes, content_type: str) -> None: ...

    def get(self, image_key: str) -> tuple[bytes, str]: ...


class _MinioResponse(Protocol):
    def read(self) -> bytes: ...
    def close(self) -> None: ...
    def release_conn(self) -> None: ...


class _MinioClient(Protocol):
    def bucket_exists(self, bucket_name: str) -> bool: ...
    def make_bucket(self, bucket_name: str) -> None: ...
    def put_object(
        self,
        bucket_name: str,
        object_name: str,
        data: io.BytesIO,
        *,
        length: int,
        content_type: str,
    ) -> object: ...
    def get_object(self, bucket_name: str, object_name: str) -> _MinioResponse: ...


def _validate_key(image_key: str, content_type: str | None = None) -> str:
    if not _IMAGE_KEY.fullmatch(image_key):
        raise ValueError("image key must be a safe identifier followed by a supported image extension")
    expected_type = _IMAGE_TYPES[Path(image_key).suffix.lower()]
    if content_type is not None and content_type.lower() != expected_type:
        raise ValueError(f"{Path(image_key).suffix.lower()} images must use {expected_type}")
    return expected_type


def _validate_image_bytes(data: bytes, content_type: str) -> None:
    signatures = {
        "image/jpeg": data.startswith(b"\xff\xd8\xff"),
        "image/png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/webp": data.startswith(b"RIFF") and data[8:12] == b"WEBP",
    }
    if not data or not signatures.get(content_type, False):
        raise ValueError(f"Image bytes do not match {content_type}")


class LocalImageStore:
    """Atomic filesystem-backed image storage for a single-machine simulation."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()

    def put(self, image_key: str, data: bytes, content_type: str) -> None:
        _validate_key(image_key, content_type)
        _validate_image_bytes(data, content_type)
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / image_key
        temporary = target.with_name(target.name + ".tmp")
        try:
            temporary.write_bytes(data)
            temporary.replace(target)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise

    def get(self, image_key: str) -> tuple[bytes, str]:
        content_type = _validate_key(image_key)
        path = self.root / image_key
        try:
            return path.read_bytes(), content_type
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                raise
            raise ImageStoreError(f"Unable to read stored image {image_key}: {exc}") from exc


class MinioImageStore:
    """MinIO/S3-backed image storage; the bucket is created on first write."""

    def __init__(
        self,
        endpoint: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        *,
        secure: bool = False,
        client: _MinioClient | None = None,
    ) -> None:
        if client is None:
            try:
                from minio import Minio
            except ImportError as exc:
                raise RuntimeError(
                    "MinIO image storage requires the 'object-store' extra: "
                    "pip install -e 'python[object-store]'"
                ) from exc
            client = Minio(endpoint, access_key=access_key, secret_key=secret_key, secure=secure)
        self.client = client
        self.bucket = bucket
        self._bucket_ready = False

    def _ensure_bucket(self) -> None:
        if self._bucket_ready:
            return
        try:
            from minio.error import S3Error
        except ImportError as exc:
            raise RuntimeError(
                "MinIO image storage requires the 'object-store' extra: "
                "pip install -e 'python[object-store]'"
            ) from exc

        try:
            if not self.client.bucket_exists(self.bucket):
                self.client.make_bucket(self.bucket)
        except S3Error as exc:
            if exc.code not in {"BucketAlreadyExists", "BucketAlreadyOwnedByYou"}:
                raise ImageStoreError(f"Unable to prepare MinIO bucket {self.bucket}: {exc.code}") from exc
        self._bucket_ready = True

    def put(self, image_key: str, data: bytes, content_type: str) -> None:
        _validate_key(image_key, content_type)
        _validate_image_bytes(data, content_type)
        self._ensure_bucket()
        try:
            from minio.error import S3Error
        except ImportError as exc:
            raise RuntimeError(
                "MinIO image storage requires the 'object-store' extra: "
                "pip install -e 'python[object-store]'"
            ) from exc
        try:
            self.client.put_object(
                self.bucket,
                image_key,
                io.BytesIO(data),
                length=len(data),
                content_type=content_type,
            )
        except S3Error as exc:
            raise ImageStoreError(f"Unable to store image in MinIO: {exc.code}") from exc

    def get(self, image_key: str) -> tuple[bytes, str]:
        content_type = _validate_key(image_key)
        try:
            from minio.error import S3Error
        except ImportError as exc:
            raise RuntimeError(
                "MinIO image storage requires the 'object-store' extra: "
                "pip install -e 'python[object-store]'"
            ) from exc
        try:
            response = self.client.get_object(self.bucket, image_key)
            try:
                return response.read(), content_type
            finally:
                response.close()
                response.release_conn()
        except S3Error as exc:
            if exc.code in {"NoSuchKey", "NoSuchObject"}:
                raise FileNotFoundError(image_key) from exc
            raise ImageStoreError(f"Unable to retrieve image from MinIO: {exc.code}") from exc


def create_image_store_from_env() -> ImageStore:
    object_store_url = os.getenv("OBJECT_STORE_URL")
    if not object_store_url:
        default_root = Path.home() / ".aerosentinel" / "media"
        return LocalImageStore(os.getenv("AEROSENTINEL_MEDIA_DIR", str(default_root)))

    parsed_url = urlsplit(object_store_url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname or parsed_url.path not in {"", "/"}:
        raise ValueError("OBJECT_STORE_URL must be an http(s) URL containing only the MinIO endpoint")
    access_key = os.getenv("OBJECT_STORE_ACCESS_KEY")
    secret_key = os.getenv("OBJECT_STORE_SECRET_KEY")
    bucket = os.getenv("OBJECT_STORE_BUCKET", "aerosentinel-images")
    if not access_key or not secret_key:
        raise ValueError("OBJECT_STORE_ACCESS_KEY and OBJECT_STORE_SECRET_KEY are required with OBJECT_STORE_URL")
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
        raise ValueError("OBJECT_STORE_BUCKET must be a valid MinIO bucket name")
    return MinioImageStore(
        parsed_url.netloc,
        access_key,
        secret_key,
        bucket,
        secure=parsed_url.scheme == "https",
    )
