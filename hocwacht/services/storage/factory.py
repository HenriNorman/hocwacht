"""Choose and construct the configured payload storage backend."""

from __future__ import annotations

from hocwacht.core.config import Settings
from hocwacht.services.storage.backend import StorageBackend
from hocwacht.services.storage.local import LocalFSBackend
from hocwacht.services.storage.s3 import S3Backend, build_s3_client


def build_storage_backend(settings: Settings) -> StorageBackend:
    """Build the backend selected by ``HOCWACHT_PAYLOAD_STORAGE_BACKEND``."""
    if settings.payload_storage_backend == "local":
        return LocalFSBackend(settings.payload_local_path)

    presign_client = None
    if settings.s3_public_endpoint_url:
        # Presigned requests are signed for the public host, while uploads and
        # reads keep using the internal endpoint.
        presign_client = build_s3_client(
            settings, endpoint_url=settings.s3_public_endpoint_url
        )
    return S3Backend(
        build_s3_client(settings),
        settings.s3_bucket_payloads,
        presign_client=presign_client,
    )
