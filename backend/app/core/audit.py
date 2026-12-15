"""Audit trail helper for recording state-changing API and CLI actions."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import AuditLog


def write_audit_log(
    session: Session,
    *,
    user_id: int | None,
    action: str,
    target: str,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Append an immutable AuditLog entry to the active SQLAlchemy session."""
    entry = AuditLog(
        user_id=user_id,
        action=action[:64],
        target=target[:128],
        details=details or {},
    )
    session.add(entry)
    return entry

