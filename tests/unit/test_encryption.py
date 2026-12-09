"""AES-GCM encryption service tests."""

from __future__ import annotations

import base64

import pytest

from hocwacht.core.encryption import (
    EncryptionError,
    EncryptionService,
    encryption_service_for_key,
)
from hocwacht.services.sources.source_service import SOURCE_SECRET_AAD

KEY = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
OTHER_KEY = base64.b64encode(b"abcdef0123456789abcdef0123456789").decode()


def _service(key: str = KEY) -> EncryptionService:
    return EncryptionService.from_secret(key)


def test_round_trip() -> None:
    service = _service()
    token = service.encrypt("super-secret", aad=SOURCE_SECRET_AAD)

    assert token.startswith("v1:")
    assert service.decrypt(token, aad=SOURCE_SECRET_AAD) == "super-secret"


def test_ciphertext_is_unique_per_call() -> None:
    service = _service()
    first = service.encrypt("same")
    second = service.encrypt("same")

    assert first != second
    assert service.decrypt(first) == service.decrypt(second) == "same"


def test_wrong_key_cannot_decrypt() -> None:
    token = _service().encrypt("secret")

    with pytest.raises(EncryptionError):
        _service(OTHER_KEY).decrypt(token)


def test_tampering_is_detected() -> None:
    service = _service()
    token = service.encrypt("secret")
    version, payload = token.split(":", 1)
    raw = bytearray(base64.urlsafe_b64decode(payload))
    raw[-1] ^= 1
    tampered = f"{version}:{base64.urlsafe_b64encode(raw).decode()}"

    with pytest.raises(EncryptionError):
        service.decrypt(tampered)


def test_aad_mismatch_is_detected() -> None:
    token = _service().encrypt("secret", aad=b"one")

    with pytest.raises(EncryptionError):
        _service().decrypt(token, aad=b"two")


def test_json_round_trip() -> None:
    service = _service()
    headers = {"Authorization": "Bearer token", "X-Custom": "value"}
    token = service.encrypt_json(headers)

    assert service.decrypt_json(token) == headers


def test_unknown_version_is_rejected() -> None:
    token = _service().encrypt("secret")
    payload = token.split(":", 1)[1]

    with pytest.raises(EncryptionError):
        _service().decrypt(f"v2:{payload}")


@pytest.mark.parametrize(
    "key",
    [
        "",
        "not-base64",
        base64.b64encode(b"too-short").decode(),
        base64.b64encode(b"x" * 33).decode(),
    ],
)
def test_invalid_keys_are_rejected(key: str) -> None:
    with pytest.raises(EncryptionError):
        EncryptionService.from_secret(key)


def test_service_cache_returns_the_same_instance() -> None:
    assert encryption_service_for_key(KEY) is encryption_service_for_key(KEY)
