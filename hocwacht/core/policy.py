"""Role-based authorization policy.

Policy lives here, not in endpoint handlers, so authorization stays consistent
as more resources are added.  A request is allowed only when both the actor's
role grants the permission and the presented API key carries it as a scope.
"""

from __future__ import annotations

from enum import StrEnum

from hocwacht.core.context import Principal
from hocwacht.core.exceptions import PermissionDeniedError
from hocwacht.core.security import Role


class Permission(StrEnum):
    """Actions that can be authorized."""

    READ = "read"
    KEYS_MANAGE = "keys:manage"
    CONFIG_DELETE = "config:delete"
    SOURCES_MANAGE = "sources:manage"
    DESTINATIONS_MANAGE = "destinations:manage"
    RULES_MANAGE = "rules:manage"
    REPLAY_EXECUTE = "replay:execute"


_ALL_PERMISSIONS = frozenset(Permission)
_DEVELOPER_PERMISSIONS = frozenset(
    {
        Permission.READ,
        Permission.SOURCES_MANAGE,
        Permission.DESTINATIONS_MANAGE,
        Permission.RULES_MANAGE,
        Permission.REPLAY_EXECUTE,
    }
)
_VIEWER_PERMISSIONS = frozenset({Permission.READ})

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: _ALL_PERMISSIONS,
    Role.ADMIN: _ALL_PERMISSIONS,
    Role.DEVELOPER: _DEVELOPER_PERMISSIONS,
    Role.VIEWER: _VIEWER_PERMISSIONS,
}


def permissions_for_role(role: Role | str) -> frozenset[Permission]:
    """Return the permissions granted by ``role``."""
    try:
        return ROLE_PERMISSIONS[Role(role)]
    except (KeyError, ValueError):
        return frozenset()


def known_scope_values() -> frozenset[str]:
    """Return every valid scope string."""
    return frozenset(permission.value for permission in Permission)


def has_permission(principal: Principal, permission: Permission) -> bool:
    """Return whether ``principal`` may perform ``permission``."""
    return (
        permission in permissions_for_role(principal.role)
        and permission.value in principal.scopes
    )


def require_permission(principal: Principal, permission: Permission) -> None:
    """Raise :class:`PermissionDeniedError` unless the action is allowed."""
    if not has_permission(principal, permission):
        raise PermissionDeniedError("You do not have permission to perform this action")
