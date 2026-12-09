"""Principal response schemas."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str


class UserSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    name: str | None = None
    role: str


class PrincipalRead(BaseModel):
    request_id: str
    org: OrganizationSummary
    actor_type: str
    actor_id: UUID
    role: str
    scopes: list[str]
    user: UserSummary | None = None
