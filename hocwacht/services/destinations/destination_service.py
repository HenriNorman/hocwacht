"""Destinations service: sensitive-header encryption helpers."""

from __future__ import annotations

from hocwacht.core.encryption import EncryptionService

DESTINATION_HEADERS_AAD = b"destination.headers"


def encrypt_headers(
    headers: dict[str, str] | None, encryption: EncryptionService
) -> str | None:
    """Encrypt a header map, or return ``None`` when there are no headers."""
    if headers is None:
        return None
    if not headers:
        return None
    return encryption.encrypt_json(headers, aad=DESTINATION_HEADERS_AAD)


def decrypt_headers(
    headers_encrypted: str | None, encryption: EncryptionService
) -> dict[str, str]:
    """Decrypt a stored header map.  Missing ciphertext means no headers."""
    if headers_encrypted is None:
        return {}
    values = encryption.decrypt_json(headers_encrypted, aad=DESTINATION_HEADERS_AAD)
    return {str(key): str(value) for key, value in values.items()}


def header_names(
    headers_encrypted: str | None, encryption: EncryptionService
) -> list[str]:
    """Return sorted header names without exposing their values."""
    return sorted(decrypt_headers(headers_encrypted, encryption))
