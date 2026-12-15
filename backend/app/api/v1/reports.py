"""CSV telemetry report export endpoint."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, ensure_device_access_and_fetch, get_current_user
from app.core.errors import ApiError
from app.db.models import Telemetry
from app.db.session import get_db_session
from app.schemas.telemetry import DEVICE_ID_PATTERN, MeasurementKey

router = APIRouter(prefix="/reports", tags=["reports"])

_CSV_CHANNELS = [key.value for key in MeasurementKey]


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _safe_csv_cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


@router.get(
    "/motors/{device_id}.csv",
    summary="Download motor telemetry history as CSV",
    responses={
        200: {
            "content": {"text/csv": {}},
            "description": "CSV export of device telemetry history.",
        }
    },
)
def export_motor_telemetry_csv(
    device_id: Annotated[str, Path(pattern=DEVICE_ID_PATTERN)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=10000)] = 1000,
) -> Response:
    """Export telemetry rows for a permitted motor device in CSV format."""
    norm_from = _as_utc(from_ts) if from_ts is not None else None
    norm_to = _as_utc(to_ts) if to_ts is not None else None
    if norm_from is not None and norm_to is not None and norm_from > norm_to:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "validation_error",
            "'from' timestamp must be <= 'to' timestamp",
        )

    ensure_device_access_and_fetch(session, current_user, device_id)

    filters = [Telemetry.device_id == device_id]
    if norm_from is not None:
        filters.append(Telemetry.ts >= norm_from)
    if norm_to is not None:
        filters.append(Telemetry.ts <= norm_to)

    rows = list(
        session.scalars(
            select(Telemetry)
            .where(*filters)
            .order_by(Telemetry.ts.desc(), Telemetry.id.desc())
            .limit(limit)
        ).all()
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    header = ["device_id", "ts", "state", "alarm_state"]
    for channel in _CSV_CHANNELS:
        header.append(channel)
        header.append(f"{channel}_status")
    writer.writerow(header)

    for row in rows:
        csv_row: list[str] = [
            _safe_csv_cell(row.device_id),
            _as_utc(row.ts).isoformat(),
            _safe_csv_cell(row.state),
            _safe_csv_cell(row.alarm_state),
        ]
        for channel in _CSV_CHANNELS:
            reading = row.measurements.get(channel)
            if isinstance(reading, dict):
                val = reading.get("value")
                csv_row.append("" if val is None else str(val))
                csv_row.append(_safe_csv_cell(reading.get("status", "")))
            else:
                csv_row.extend(["", ""])
        writer.writerow(csv_row)

    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{device_id}-telemetry.csv"',
            "Cache-Control": "no-store",
        },
    )

