"""SeaweedFS / S3 object storage backend.

boto3 is synchronous.  Every call is wrapped in :func:`asyncio.to_thread` so the
API event loop is never blocked by an upload, download, or presign operation.
"""

from __future__ import annotations

import asyncio
from typing import Any

import boto3
from botocore.client import BaseClient
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

from hocwacht.core.config import Settings
from hocwacht.services.storage.backend import (
    PAYLOAD_CONTENT_TYPE,
    StorageError,
    StorageObjectNotFound,
    StoredObject,
)

_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


def build_s3_client(
    settings: Settings,
    *,
    endpoint_url: str | None = None,
    timeout_seconds: float | None = None,
    max_attempts: int = 3,
) -> BaseClient:
    """Create a path-style SigV4 S3 client for SeaweedFS."""
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url or settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=timeout_seconds or settings.payload_storage_timeout_seconds,
            read_timeout=timeout_seconds or settings.payload_storage_timeout_seconds,
            retries={"max_attempts": max_attempts, "mode": "standard"},
        ),
    )


class S3Backend:
    """Store payloads in an S3-compatible bucket."""

    def __init__(
        self,
        client: BaseClient,
        bucket: str,
        *,
        presign_client: BaseClient | None = None,
    ) -> None:
        self._client = client
        self._bucket = bucket
        self._presign_client = presign_client or client

    async def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = PAYLOAD_CONTENT_TYPE,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Could not upload {key!r}: {exc}") from exc

    async def get_object(self, key: str) -> bytes:
        try:
            response = await asyncio.to_thread(
                self._client.get_object, Bucket=self._bucket, Key=key
            )
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in _NOT_FOUND_CODES:
                raise StorageObjectNotFound(key) from exc
            raise StorageError(f"Could not download {key!r}: {exc}") from exc
        except BotoCoreError as exc:
            raise StorageError(f"Could not download {key!r}: {exc}") from exc

        body: Any = response["Body"]
        try:
            data = await asyncio.to_thread(body.read)
        except BotoCoreError as exc:
            raise StorageError(f"Could not read {key!r}: {exc}") from exc
        finally:
            body.close()
        return bytes(data)

    async def delete_object(self, key: str) -> None:
        try:
            await asyncio.to_thread(
                self._client.delete_object, Bucket=self._bucket, Key=key
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Could not delete {key!r}: {exc}") from exc

    async def presign_get(self, key: str, *, expires_in: int) -> str:
        try:
            return await asyncio.to_thread(
                self._presign_client.generate_presigned_url,
                "get_object",
                Params={"Bucket": self._bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Could not presign {key!r}: {exc}") from exc

    async def list_objects(self, prefix: str) -> list[StoredObject]:
        def _list() -> list[StoredObject]:
            objects: list[StoredObject] = []
            token: str | None = None
            while True:
                kwargs: dict[str, Any] = {
                    "Bucket": self._bucket,
                    "Prefix": prefix,
                }
                if token is not None:
                    kwargs["ContinuationToken"] = token
                response = self._client.list_objects_v2(**kwargs)
                for item in response.get("Contents", []):
                    objects.append(
                        StoredObject(
                            key=str(item["Key"]),
                            last_modified=item.get("LastModified"),
                        )
                    )
                if not response.get("IsTruncated"):
                    return objects
                token = response.get("NextContinuationToken")

        try:
            return await asyncio.to_thread(_list)
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Could not list {prefix!r}: {exc}") from exc

    async def close(self) -> None:
        seen: set[int] = set()
        for client in (self._client, self._presign_client):
            if id(client) in seen:
                continue
            seen.add(id(client))
            close = getattr(client, "close", None)
            if close is not None:
                await asyncio.to_thread(close)
