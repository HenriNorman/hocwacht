"""Authenticated request context."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from hocwacht.core.security import ActorType, Role


@dataclass(frozen=True, slots=True)
class Principal:
    """The identity resolved for an authenticated request.

    ``org_id`` always comes from the stored API key, never from client input.
    Every tenant-scoped query must filter on this value.
    """

    request_id: str
    org_id: UUID
    actor_type: ActorType
    actor_id: UUID
    role: Role
    scopes: frozenset[str]
    user_id: UUID | None = None
    api_key_id: UUID | None = None


# The course material calls this the request context; keep both names so the
# term is discoverable without introducing a second type.
RequestContext = Principal
