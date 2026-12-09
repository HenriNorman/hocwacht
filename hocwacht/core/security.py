"""API key generation, hashing, and verification.

Keys use the format ``hoc_live_<prefix>_<secret>``.  Only the public prefix and
a SHA-256 hash of the full key are persisted; the raw key is returned exactly
once at creation time and can never be recovered afterwards.

The keys are high-entropy random values, so a fast hash is appropriate for
lookup.  Password hashing functions (bcrypt/argon2) are deliberately not used
here: they would add latency to every authenticated request without a security
benefit for 256-bit random secrets.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from enum import StrEnum

KEY_PREFIX = "hoc_live"
_PREFIX_BYTES = 8  # 16 hex characters
_SECRET_BYTES = 32  # 64 hex characters
_MAX_KEY_LENGTH = 512
_PREFIX_PATTERN = re.compile(r"^[0-9a-f]{16}$")
_SECRET_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class Role(StrEnum):
    """Roles assignable to users and therefore to API keys."""

    OWNER = "owner"
    ADMIN = "admin"
    DEVELOPER = "developer"
    VIEWER = "viewer"


class ActorType(StrEnum):
    """Who performed an action."""

    API_KEY = "api_key"
    USER = "user"
    SYSTEM = "system"
    SOURCE = "source"


@dataclass(frozen=True, slots=True)
class ParsedApiKey:
    """The components of a well-formed API key."""

    raw: str
    prefix: str
    secret: str


def generate_api_key() -> tuple[str, str]:
    """Return ``(raw_key, prefix)`` for a new API key."""
    prefix = secrets.token_hex(_PREFIX_BYTES)
    secret = secrets.token_hex(_SECRET_BYTES)
    return f"{KEY_PREFIX}_{prefix}_{secret}", prefix


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 lookup hash for ``raw_key``."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def parse_api_key(raw_key: str) -> ParsedApiKey | None:
    """Parse an API key, returning ``None`` when it is malformed."""
    if not raw_key or len(raw_key) > _MAX_KEY_LENGTH:
        return None

    parts = raw_key.split("_")
    if len(parts) != 4:
        return None

    scheme, mode, prefix, secret = parts
    if f"{scheme}_{mode}" != KEY_PREFIX:
        return None
    if not _PREFIX_PATTERN.fullmatch(prefix):
        return None
    if not _SECRET_PATTERN.fullmatch(secret):
        return None

    return ParsedApiKey(raw=raw_key, prefix=prefix, secret=secret)


def verify_api_key(raw_key: str, stored_hash: str) -> bool:
    """Constant-time comparison of a presented key against a stored hash."""
    if not stored_hash:
        return False
    return hmac.compare_digest(hash_api_key(raw_key), stored_hash)
