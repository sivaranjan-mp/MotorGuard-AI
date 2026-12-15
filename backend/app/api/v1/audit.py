"""Admin-only audit log query endpoint."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.security import UserRole
from app.db.models import AuditLog
from app.db.session import get_db_session
from app.schemas.api import AuditLogPageResponse, AuditLogResponse

router = APIRouter(
    prefix="/audit-logs",
    tags=["audit"],
    dependencies=[Depends(require_roles(UserRole.ADMIN))],
)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@router.get(
    "",
    response_model=AuditLogPageResponse,
    summary="List immutable audit log entries (admin only)",
)
def list_audit_logs(
    session: Annotated[Session, Depends(get_db_session)],
    user_id: Annotated[int | None, Query(ge=1)] = None,
    action: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditLogPageResponse:
    """Return paginated audit log entries ordered newest-first."""
    filters = []
    if user_id is not None:
        filters.append(AuditLog.user_id == user_id)
    if action is not None:
        filters.append(AuditLog.action == action)

    total = int(session.scalar(select(func.count(AuditLog.id)).where(*filters)) or 0)
    rows = list(
        session.scalars(
            select(AuditLog)
            .where(*filters)
            .order_by(AuditLog.ts.desc(), AuditLog.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    items = [
        AuditLogResponse(
            id=row.id,
            ts=_as_utc(row.ts),
            user_id=row.user_id,
            action=row.action,
            target=row.target,
            details=row.details,
        )
        for row in rows
    ]
    return AuditLogPageResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )

