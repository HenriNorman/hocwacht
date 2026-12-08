"""Configuration fail-fast tests."""

from __future__ import annotations

import pytest

from hocwacht.core.config import get_settings


def test_missing_required_settings_fail_immediately(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.chdir(tmp_path)
    for name in (
        "HOCWACHT_SECRET_KEY",
        "HOCWACHT_DATABASE_URL",
        "HOCWACHT_REDIS_URL",
        "HOCWACHT_S3_ENDPOINT_URL",
        "HOCWACHT_S3_ACCESS_KEY",
        "HOCWACHT_S3_SECRET_KEY",
        "HOCWACHT_S3_BUCKET_PAYLOADS",
    ):
        monkeypatch.delenv(name, raising=False)

    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="HOCWACHT_DATABASE_URL"):
            get_settings()
    finally:
        get_settings.cache_clear()
