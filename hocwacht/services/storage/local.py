"""Filesystem storage backend.

This backend exists so the test suite and local development can exercise
object storage without running SeaweedFS.  It is not intended for production:
presigned URLs are ``file://`` URIs, so download links only work on the host
that can read the configured directory.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from hocwacht.services.storage.backend import (
    PAYLOAD_CONTENT_TYPE,
    StorageError,
    StorageObjectNotFound,
    StoredObject,
)


class LocalFSBackend:
    """Store payloads as files below a single root directory."""

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root).expanduser().resolve()

    def _path_for(self, key: str) -> Path:
        relative = Path(key)
        if relative.is_absolute() or ".." in relative.parts:
            raise StorageError(f"Invalid object key: {key!r}")
        path = (self._root / relative).resolve()
        if not path.is_relative_to(self._root):
            raise StorageError(f"Object key escapes the storage root: {key!r}")
        return path

    async def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = PAYLOAD_CONTENT_TYPE,
    ) -> None:
        del content_type
        path = self._path_for(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        try:
            await asyncio.to_thread(_write)
        except OSError as exc:
            raise StorageError(f"Could not write {key!r}: {exc}") from exc

    async def get_object(self, key: str) -> bytes:
        path = self._path_for(key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except FileNotFoundError as exc:
            raise StorageObjectNotFound(key) from exc
        except OSError as exc:
            raise StorageError(f"Could not read {key!r}: {exc}") from exc

    async def delete_object(self, key: str) -> None:
        path = self._path_for(key)
        try:
            await asyncio.to_thread(path.unlink, True)
        except OSError as exc:
            raise StorageError(f"Could not delete {key!r}: {exc}") from exc

    async def presign_get(self, key: str, *, expires_in: int) -> str:
        del expires_in
        return self._path_for(key).as_uri()

    async def list_objects(self, prefix: str) -> list[StoredObject]:
        base = self._path_for(prefix) if prefix else self._root

        def _list() -> list[StoredObject]:
            if not base.exists():
                return []
            objects: list[StoredObject] = []
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                stat = path.stat()
                objects.append(
                    StoredObject(
                        key=path.relative_to(self._root).as_posix(),
                        last_modified=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                    )
                )
            return objects

        try:
            return await asyncio.to_thread(_list)
        except OSError as exc:
            raise StorageError(f"Could not list {prefix!r}: {exc}") from exc

    async def close(self) -> None:
        return None
