"""Destination request and response schemas."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DestinationMethod(StrEnum):
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"


class RetryPolicy(StrEnum):
    NONE = "none"
    FIXED = "fixed"
    EXPONENTIAL = "exponential"


_MAX_HEADERS = 20
_MAX_HEADER_NAME_LENGTH = 256
_MAX_HEADER_VALUE_LENGTH = 4096


def _validate_headers(
    value: dict[str, str] | None,
) -> dict[str, str] | None:
    if value is None:
        return None
    if len(value) > _MAX_HEADERS:
        raise ValueError(f"At most {_MAX_HEADERS} headers are allowed")
    for name, header_value in value.items():
        if not name or len(name) > _MAX_HEADER_NAME_LENGTH:
            raise ValueError("Header names must be 1-256 characters")
        if any(char in name for char in "\r\n:"):
            raise ValueError("Header names must not contain CR, LF or ':'")
        if len(header_value) > _MAX_HEADER_VALUE_LENGTH:
            raise ValueError("Header values must be at most 4096 characters")
        if "\r" in header_value or "\n" in header_value:
            raise ValueError("Header values must not contain CR or LF")
    return value


class DestinationCreate(BaseModel):
    """Create a destination."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=1, max_length=2048)
    method: DestinationMethod = DestinationMethod.POST
    timeout_seconds: int = Field(default=10, ge=1, le=300)
    retry_policy: RetryPolicy = RetryPolicy.EXPONENTIAL
    max_attempts: int = Field(default=5, ge=1, le=20)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100000)
    headers: dict[str, str] | None = None

    @field_validator("url")
    @classmethod
    def _strip_url(cls, value: str) -> str:
        return value.strip()

    @field_validator("headers")
    @classmethod
    def _check_headers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_headers(value)


class DestinationUpdate(BaseModel):
    """Patch a destination.  Omitted fields are left unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    method: DestinationMethod | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=300)
    retry_policy: RetryPolicy | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=20)
    rate_limit_per_minute: int | None = Field(default=None, ge=1, le=100000)
    headers: dict[str, str] | None = None

    @field_validator("url")
    @classmethod
    def _strip_url(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None

    @field_validator("headers")
    @classmethod
    def _check_headers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        return _validate_headers(value)


class DestinationRead(BaseModel):
    """Public destination representation.

    Header names are visible; header values and ciphertext never are.
    """

    id: UUID
    name: str
    url: str
    method: str
    timeout_seconds: int
    retry_policy: str
    max_attempts: int
    rate_limit_per_minute: int | None = None
    header_names: list[str]
    version: int
    created_at: datetime
    updated_at: datetime


class DestinationList(BaseModel):
    items: list[DestinationRead]
    total: int
