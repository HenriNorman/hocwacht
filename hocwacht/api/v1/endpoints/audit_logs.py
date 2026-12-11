"""Audit history endpoint."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from hocwacht.api.auth import PrincipalDep
from hocwacht.api.deps import DbSession
from hocwacht.core.exceptions import HocwachtError
from hocwacht.core.policy import Permission, require_permission
from hocwacht.models.audit_log import AuditLog
from hocwacht.repositories import audit_log_repo
from hocwacht.schemas.audit_log import AuditLogList, AuditLogRead
from hocwacht.utils.cursor import decode_audit_cursor, encode_audit_cursor
from hocwacht.utils.time import ensure_utc

router = APIRouter(prefix="/audit-logs", tags=["audit"])

_MAX_LIMIT = 200


def _to_read(entry: AuditLog) -> AuditLogRead:
    return AuditLogRead(
        id=entry.id,
        actor_type=entry.actor_type,
        actor_id=entry.actor_id,
        action=entry.action,
        resource_type=entry.resource_type,
        resource_id=entry.resource_id,
        metadata=entry.event_metadata or {},
        request_id=entry.request_id,
        created_at=entry.created_at,
    )


@router.get(
    "",
    response_model=AuditLogList,
    summary="List the caller's organization's audit history",
)
async def list_audit_logs(
    principal: PrincipalDep,
    session: DbSession,
    action: Annotated[str | None, Query()] = None,
    resource_type: Annotated[str | None, Query()] = None,
    resource_id: Annotated[str | None, Query()] = None,
    actor_type: Annotated[str | None, Query()] = None,
    created_after: Annotated[datetime | None, Query()] = None,
    created_before: Annotated[datetime | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1)] = 50,
) -> AuditLogList:
    """Return audit rows ordered by ``created_at DESC, id DESC``.

    Every filter is applied inside the caller's organization; a cross-tenant
    resource ID simply returns no rows.  The response includes an opaque
    ``next_cursor`` when another page exists.
    """
    require_permission(principal, Permission.READ)

    cursor_created_at = None
    cursor_id = None
    if cursor:
        try:
            cursor_created_at, cursor_id = decode_audit_cursor(cursor)
        except ValueError as exc:
            raise HocwachtError(
                "Invalid cursor", code="invalid_cursor", status_code=400
            ) from exc

    after = ensure_utc(created_after) if created_after is not None else None
    before = ensure_utc(created_before) if created_before is not None else None
    if after is not None and before is not None and after > before:
        raise HocwachtError(
            "created_after must not be later than created_before",
            code="invalid_time_range",
            status_code=400,
        )

    page_size = min(limit, _MAX_LIMIT)
    entries = await audit_log_repo.list_for_org(
        session,
        principal.org_id,
        limit=page_size + 1,
        cursor_created_at=cursor_created_at,
        cursor_id=cursor_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        actor_type=actor_type,
        created_after=after,
        created_before=before,
    )
    has_more = len(entries) > page_size
    page = entries[:page_size]
    next_cursor = (
        encode_audit_cursor(page[-1].created_at, page[-1].id)
        if has_more and page
        else None
    )
    return AuditLogList(
        items=[_to_read(entry) for entry in page],
        next_cursor=next_cursor,
        has_more=has_more,
    )
