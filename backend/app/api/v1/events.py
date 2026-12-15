"""Advisory events query, acknowledgement, and human reset-record endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.audit import write_audit_log
from app.core.errors import ApiError
from app.core.security import UserRole
from app.db.models import Event
from app.db.session import get_db_session
from app.rules.types import EventCategory, EventSeverity
from app.schemas.api import EventActionRequest, EventPageResponse, EventResponse
from app.schemas.telemetry import DEVICE_ID_PATTERN

router = APIRouter(prefix="/events", tags=["events"])


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _event_to_response(event: Event) -> EventResponse:
    ts = _as_utc(event.ts)
    assert ts is not None
    return EventResponse(
        id=event.id,
        device_id=event.device_id,
        ts=ts,
        category=event.category,
        severity=event.severity,
        code=event.code,
        message=event.message,
        details=event.details,
        cleared_at=_as_utc(event.cleared_at),
        acknowledged_by=event.acknowledged_by,
        acknowledged_at=_as_utc(event.acknowledged_at),
        reset_by=event.reset_by,
        reset_at=_as_utc(event.reset_at),
    )


@router.get(
    "",
    response_model=EventPageResponse,
    summary="List advisory events with optional filtering",
)
def list_events(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    device_id: Annotated[str | None, Query(pattern=DEVICE_ID_PATTERN)] = None,
    category: Annotated[EventCategory | None, Query()] = None,
    severity: Annotated[EventSeverity | None, Query()] = None,
    open_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EventPageResponse:
    """List advisory events filtered by device permissions and query parameters."""
    if device_id is not None and not current_user.can_access_device(device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{device_id}' is not permitted",
        )

    filters = []
    if device_id is not None:
        filters.append(Event.device_id == device_id)
    elif not current_user.all_devices_access:
        if not current_user.permitted_device_ids:
            return EventPageResponse(
                items=[],
                total=0,
                limit=limit,
                offset=offset,
                has_more=False,
            )
        filters.append(Event.device_id.in_(current_user.permitted_device_ids))

    if category is not None:
        filters.append(Event.category == category.value)
    if severity is not None:
        filters.append(Event.severity == severity.value)
    if open_only:
        filters.append(Event.cleared_at.is_(None))

    total = int(session.scalar(select(func.count(Event.id)).where(*filters)) or 0)
    rows = list(
        session.scalars(
            select(Event)
            .where(*filters)
            .order_by(Event.ts.desc(), Event.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    items = [_event_to_response(row) for row in rows]
    return EventPageResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )


@router.post(
    "/{event_id}/acknowledge",
    response_model=EventResponse,
    summary="Acknowledge an advisory event",
)
def acknowledge_event(
    event_id: Annotated[int, Path(ge=1)],
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles(UserRole.ADMIN, UserRole.ENGINEER, UserRole.OPERATOR)),
    ],
    session: Annotated[Session, Depends(get_db_session)],
    payload: EventActionRequest | None = None,
) -> EventResponse:
    """Record operator/engineer acknowledgement of an advisory event (writes audit_log)."""
    event = session.get(Event, event_id)
    if event is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "event_not_found",
            f"Event {event_id} was not found",
        )

    if not current_user.can_access_device(event.device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{event.device_id}' is not permitted",
        )

    if event.acknowledged_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "already_acknowledged",
            f"Event {event_id} has already been acknowledged",
        )

    now = datetime.now(UTC)
    note = payload.note if payload is not None else None
    event.acknowledged_by = current_user.user.id
    event.acknowledged_at = now
    if note is not None:
        event.details = {**event.details, "acknowledge_note": note}

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="event.acknowledge",
        target=f"event:{event.id}",
        details={
            "device_id": event.device_id,
            "code": event.code,
            "note": note,
        },
    )
    session.commit()
    session.refresh(event)
    return _event_to_response(event)


@router.post(
    "/{event_id}/reset-record",
    response_model=EventResponse,
    summary="Record authorized confirmation that a fault was cleared (advisory only)",
    description=(
        "Records in the advisory log that an authorized engineer or administrator confirmed "
        "the fault condition was cleared in the field. This endpoint does NOT control hardware, "
        "does NOT switch relays or contactors, and does NOT restart any motor."
    ),
)
def record_event_reset(
    event_id: Annotated[int, Path(ge=1)],
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles(UserRole.ADMIN, UserRole.ENGINEER)),
    ],
    session: Annotated[Session, Depends(get_db_session)],
    payload: EventActionRequest | None = None,
) -> EventResponse:
    """Record that an authorized person confirmed the fault was cleared (no hardware control)."""
    event = session.get(Event, event_id)
    if event is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "event_not_found",
            f"Event {event_id} was not found",
        )

    if not current_user.can_access_device(event.device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{event.device_id}' is not permitted",
        )

    if event.reset_at is not None:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "already_reset_recorded",
            f"Event {event_id} already has a reset confirmation recorded",
        )

    now = datetime.now(UTC)
    note = payload.note if payload is not None else None
    event.reset_by = current_user.user.id
    event.reset_at = now
    if note is not None:
        event.details = {**event.details, "reset_record_note": note}

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="event.reset_record",
        target=f"event:{event.id}",
        details={
            "device_id": event.device_id,
            "code": event.code,
            "advisory_only": True,
            "hardware_control": False,
            "note": note,
        },
    )
    session.commit()
    session.refresh(event)
    return _event_to_response(event)

