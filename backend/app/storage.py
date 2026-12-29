import io

from minio import Minio
from minio.error import S3Error

from .config import get_settings

settings = get_settings()


def get_client() -> Minio:
    return Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
    )


def ensure_bucket() -> None:
    client = get_client()
    if not client.bucket_exists(settings.minio_bucket):
        client.make_bucket(settings.minio_bucket)


def put_object(object_key: str, data: bytes, content_type: str = "application/pdf") -> None:
    client = get_client()
    ensure_bucket()
    client.put_object(
        settings.minio_bucket,
        object_key,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type,
    )


def get_object_bytes(object_key: str) -> bytes:
    client = get_client()
    response = None
    try:
        response = client.get_object(settings.minio_bucket, object_key)
        return response.read()
    finally:
        if response is not None:
            response.close()
            response.release_conn()


def delete_object(object_key: str) -> None:
    client = get_client()
    client.remove_object(settings.minio_bucket, object_key)


__all__ = [
    "get_client",
    "ensure_bucket",
    "put_object",
    "get_object_bytes",
    "delete_object",
    "S3Error",
]
