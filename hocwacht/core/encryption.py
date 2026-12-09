"""Authenticated encryption for secrets stored at rest.

Values are encrypted with AES-256-GCM and serialised as::

    v1:<urlsafe-base64(nonce || ciphertext || tag)>

The version prefix leaves room for key rotation later.  The key itself comes
from ``HOCWACHT_ENCRYPTION_KEY`` (base64-encoded 32 bytes).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

KEY_VERSION = "v1"
_NONCE_BYTES = 12
_KEY_BYTES = 32


class EncryptionError(ValueError):
    """Raised when a ciphertext cannot be decrypted or is malformed."""


@dataclass(frozen=True, slots=True)
class EncryptionService:
    """AES-GCM encryption bound to one key version."""

    key: bytes
    key_version: str = KEY_VERSION

    def __post_init__(self) -> None:
        if len(self.key) != _KEY_BYTES:
            raise ValueError("Encryption key must be exactly 32 bytes")

    @classmethod
    def from_secret(cls, secret: SecretStr | str) -> EncryptionService:
        raw = secret.get_secret_value() if isinstance(secret, SecretStr) else secret
        try:
            key = base64.b64decode(raw.strip(), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise EncryptionError("Encryption key is not valid base64") from exc
        if len(key) != _KEY_BYTES:
            raise EncryptionError("Encryption key must decode to 32 bytes")
        return cls(key=key)

    def encrypt(self, plaintext: str, *, aad: bytes = b"") -> str:
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = AESGCM(self.key).encrypt(nonce, plaintext.encode("utf-8"), aad)
        payload = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{self.key_version}:{payload}"

    def decrypt(self, token: str, *, aad: bytes = b"") -> str:
        version, separator, payload = token.partition(":")
        if not separator or version != self.key_version:
            raise EncryptionError("Unsupported or malformed ciphertext")

        try:
            raw = base64.urlsafe_b64decode(payload.encode("ascii"))
            nonce, ciphertext = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
            plaintext = AESGCM(self.key).decrypt(nonce, ciphertext, aad)
        except (binascii.Error, InvalidTag, ValueError) as exc:
            raise EncryptionError("Ciphertext could not be decrypted") from exc
        return plaintext.decode("utf-8")

    def encrypt_json(self, data: Mapping[str, Any], *, aad: bytes = b"") -> str:
        return self.encrypt(
            json.dumps(data, separators=(",", ":"), sort_keys=True), aad=aad
        )

    def decrypt_json(self, token: str, *, aad: bytes = b"") -> dict[str, Any]:
        value = json.loads(self.decrypt(token, aad=aad))
        if not isinstance(value, dict):
            raise EncryptionError("Decrypted payload is not an object")
        return value


@lru_cache(maxsize=8)
def encryption_service_for_key(secret: str) -> EncryptionService:
    """Cache services by key material so requests reuse the parsed key."""
    return EncryptionService.from_secret(secret)
