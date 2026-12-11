"""Unit tests for the payload storage primitives.

These cover key/checksum helpers, the filesystem backend, the S3 adapter with a
fake boto3 client, and the download capability token.  No network is used.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError

from hocwacht.core.exceptions import DownloadTokenError
from hocwacht.services.storage.backend import (
    StorageError,
    StorageObjectNotFound,
    payload_object_key,
    sha256_hex,
)
from hocwacht.services.storage.download_token import (
    issue_download_token,
    verify_download_token,
)
from hocwacht.services.storage.local import LocalFSBackend
from hocwacht.services.storage.s3 import S3Backend


def test_sha256_hex_matches_hashlib() -> None:
    data = b'{"hello":"world"}'
    assert sha256_hex(data) == hashlib.sha256(data).hexdigest()


def test_payload_object_key_layout() -> None:
    org_id = uuid4()
    event_id = uuid4()
    received_at = datetime(2026, 3, 4, 5, 6, 7, tzinfo=UTC)

    key = payload_object_key(org_id=org_id, received_at=received_at, event_id=event_id)

    assert key == f"hocwacht/{org_id}/2026/03/04/{event_id}.json"


async def test_local_backend_roundtrip(tmp_path) -> None:
    backend = LocalFSBackend(tmp_path)
    key = f"hocwacht/{uuid4()}/2026/01/01/{uuid4()}.json"

    await backend.put_object(key, b'{"a":1}')
    assert await backend.get_object(key) == b'{"a":1}'

    listed = await backend.list_objects("hocwacht/")
    assert [entry.key for entry in listed] == [key]
    assert listed[0].last_modified is not None

    await backend.delete_object(key)
    with pytest.raises(StorageObjectNotFound):
        await backend.get_object(key)
    # Deleting a missing object is idempotent.
    await backend.delete_object(key)


async def test_local_backend_rejects_path_traversal(tmp_path) -> None:
    backend = LocalFSBackend(tmp_path)
    with pytest.raises(StorageError):
        await backend.put_object("../escape.json", b"nope")
    with pytest.raises(StorageError):
        await backend.get_object("/etc/passwd")


class _FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.closed = False

    def read(self) -> bytes:
        return self._data

    def close(self) -> None:
        self.closed = True


class _FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.presigned: list[tuple[str, int]] = []
        self.pages: list[dict] | None = None
        self.closed = False

    def put_object(self, *, Bucket, Key, Body, ContentType):
        del ContentType
        self.objects[(Bucket, Key)] = Body

    def get_object(self, *, Bucket, Key):
        try:
            return {"Body": _FakeBody(self.objects[(Bucket, Key)])}
        except KeyError as exc:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject") from exc

    def delete_object(self, *, Bucket, Key):
        self.objects.pop((Bucket, Key), None)

    def generate_presigned_url(self, operation, *, Params, ExpiresIn):
        assert operation == "get_object"
        self.presigned.append((Params["Key"], ExpiresIn))
        return f"https://signed.example/{Params['Key']}?exp={ExpiresIn}"

    def list_objects_v2(self, *, Bucket, Prefix, ContinuationToken=None):
        if self.pages is not None:
            index = 0 if ContinuationToken is None else int(ContinuationToken)
            page = self.pages[index]
            response = {"Contents": page.get("Contents", [])}
            if index + 1 < len(self.pages):
                response["IsTruncated"] = True
                response["NextContinuationToken"] = str(index + 1)
            else:
                response["IsTruncated"] = False
            return response
        contents = [
            {"Key": key}
            for (bucket, key) in self.objects
            if bucket == Bucket and key.startswith(Prefix)
        ]
        return {"Contents": contents, "IsTruncated": False}

    def close(self) -> None:
        self.closed = True


async def test_s3_backend_roundtrip_and_presign() -> None:
    client = _FakeS3Client()
    backend = S3Backend(client, "bucket")

    await backend.put_object("key/a.json", b"payload")
    assert await backend.get_object("key/a.json") == b"payload"

    url = await backend.presign_get("key/a.json", expires_in=60)
    assert url.endswith("exp=60")
    assert client.presigned == [("key/a.json", 60)]

    await backend.delete_object("key/a.json")
    with pytest.raises(StorageObjectNotFound):
        await backend.get_object("key/a.json")

    await backend.close()
    assert client.closed is True


async def test_s3_backend_lists_all_pages() -> None:
    client = _FakeS3Client()
    client.pages = [
        {"Contents": [{"Key": "p/a.json"}]},
        {"Contents": [{"Key": "p/b.json"}]},
    ]
    backend = S3Backend(client, "bucket")

    objects = await backend.list_objects("p/")

    assert [entry.key for entry in objects] == ["p/a.json", "p/b.json"]


def test_download_token_roundtrip() -> None:
    org_id = uuid4()
    event_id = uuid4()
    token = issue_download_token(
        secret="secret",
        org_id=org_id,
        event_id=event_id,
        ttl_seconds=60,
    )

    claims = verify_download_token(secret="secret", token=token)
    assert claims.org_id == org_id
    assert claims.event_id == event_id
    assert claims.expires_at > datetime.now(tz=UTC)


def test_download_token_expires() -> None:
    token = issue_download_token(
        secret="secret",
        org_id=uuid4(),
        event_id=uuid4(),
        ttl_seconds=60,
        now=datetime.now(tz=UTC) - timedelta(minutes=5),
    )
    with pytest.raises(DownloadTokenError) as excinfo:
        verify_download_token(secret="secret", token=token)
    assert excinfo.value.code == "download_expired"


def test_download_token_rejects_tampering() -> None:
    token = issue_download_token(
        secret="secret",
        org_id=uuid4(),
        event_id=uuid4(),
        ttl_seconds=60,
    )
    body, signature = token.split(".", 1)
    with pytest.raises(DownloadTokenError) as excinfo:
        verify_download_token(secret="secret", token=f"{body}.{signature[:-1]}0")
    assert excinfo.value.code == "invalid_download_token"

    with pytest.raises(DownloadTokenError):
        verify_download_token(secret="other-secret", token=token)
