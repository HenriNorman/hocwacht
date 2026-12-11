"""Payload object storage.

The public surface is the backend protocol plus the key/checksum helpers.
Endpoints depend on :class:`StorageBackend`, never on boto3 directly.
"""

from __future__ import annotations

from hocwacht.services.storage.backend import (
    PAYLOAD_CONTENT_TYPE,
    StorageBackend,
    StorageError,
    StorageObjectNotFound,
    StoredObject,
    payload_object_key,
    sha256_hex,
)
from hocwacht.services.storage.download_token import (
    DownloadClaims,
    issue_download_token,
    verify_download_token,
)
from hocwacht.services.storage.factory import build_storage_backend
from hocwacht.services.storage.local import LocalFSBackend
from hocwacht.services.storage.retention import (
    RetentionResult,
    purge_expired_payloads,
)
from hocwacht.services.storage.s3 import S3Backend, build_s3_client

__all__ = [
    "PAYLOAD_CONTENT_TYPE",
    "DownloadClaims",
    "LocalFSBackend",
    "RetentionResult",
    "S3Backend",
    "StorageBackend",
    "StorageError",
    "StorageObjectNotFound",
    "StoredObject",
    "build_s3_client",
    "build_storage_backend",
    "issue_download_token",
    "payload_object_key",
    "purge_expired_payloads",
    "sha256_hex",
    "verify_download_token",
]
