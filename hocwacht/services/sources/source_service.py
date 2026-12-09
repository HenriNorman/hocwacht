"""Sources service: slug generation and signing-secret lifecycle."""

from __future__ import annotations

import re
import secrets
import unicodedata
from uuid import UUID

from hocwacht.core.encryption import EncryptionService
from hocwacht.models.source import Source

SOURCE_SECRET_AAD = b"source.signing_secret"
_SLUG_MAX_LENGTH = 80
_SLUG_PATTERN = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    """Turn a display name into a URL-safe slug."""
    normalised = unicodedata.normalize("NFKD", value)
    ascii_value = normalised.encode("ascii", "ignore").decode("ascii").lower()
    slug = _SLUG_PATTERN.sub("-", ascii_value).strip("-")
    slug = slug[:_SLUG_MAX_LENGTH].strip("-")
    return slug or "source"


def unique_slug(name: str, existing: set[str]) -> str:
    """Return a slug derived from ``name`` that is not in ``existing``."""
    base = slugify(name)
    if base not in existing:
        return base

    counter = 2
    while True:
        suffix = f"-{counter}"
        candidate = f"{base[: _SLUG_MAX_LENGTH - len(suffix)].rstrip('-')}{suffix}"
        if candidate not in existing:
            return candidate
        counter += 1


def generate_signing_secret() -> str:
    """Generate a high-entropy webhook signing secret."""
    return secrets.token_urlsafe(32)


def create_source(
    *,
    org_id: UUID,
    name: str,
    description: str | None,
    existing_slugs: set[str],
    encryption: EncryptionService,
    max_payload_bytes: int,
) -> tuple[Source, str]:
    """Build a source and its one-time plaintext signing secret."""
    raw_secret = generate_signing_secret()
    source = Source(
        org_id=org_id,
        name=name,
        slug=unique_slug(name, existing_slugs),
        description=description,
        signing_secret_encrypted=encryption.encrypt(raw_secret, aad=SOURCE_SECRET_AAD),
        max_payload_bytes=max_payload_bytes,
    )
    return source, raw_secret


def rotate_source_secret(source: Source, encryption: EncryptionService) -> str:
    """Replace ``source``'s signing secret and return the new plaintext once."""
    raw_secret = generate_signing_secret()
    source.signing_secret_encrypted = encryption.encrypt(
        raw_secret, aad=SOURCE_SECRET_AAD
    )
    source.version += 1
    return raw_secret


def decrypt_signing_secret(source: Source, encryption: EncryptionService) -> str:
    """Decrypt a stored signing secret (used by future ingestion code/tests)."""
    return encryption.decrypt(source.signing_secret_encrypted, aad=SOURCE_SECRET_AAD)
