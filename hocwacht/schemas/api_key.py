"""API key request and response schemas."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from hocwacht.utils.time import ensure_utc, utcnow


class ApiKeyCreate(BaseModel):
    """Create an API key.  The raw key is returned in the response only."""

    name: str = Field(min_length=1, max_length=255)
    scopes: list[str] | None = None
    expires_at: datetime | None = None

    @field_validator("expires_at")
    @classmethod
    def _expiry_must_be_in_the_future(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        value = ensure_utc(value)
        if value <= utcnow():
            raise ValueError("expires_at must be in the future")
        return value


class ApiKeyRead(BaseModel):
    """Public representation of a key.  Never includes the hash or raw key."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    prefix: str
    scopes: list[str]
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class ApiKeyCreated(ApiKeyRead):
    """Response returned once, immediately after key creation."""

    key: str


class ApiKeyList(BaseModel):
    items: list[ApiKeyRead]
    total: int
