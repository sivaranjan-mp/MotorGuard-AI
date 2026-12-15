"""Read-only motor status and paginated/downsampled telemetry endpoints."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Path, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import (
    CurrentUser,
    ensure_device_access_and_fetch,
    get_app_settings,
    get_current_user,
)
from app.core.config import Settings
from app.core.errors import ApiError
from app.db.models import Device, Event, MotorProfile, Telemetry
from app.db.session import get_db_session
from app.health_score import OpenEventInput, TelemetrySample, compute_motor_health_score
from app.rules.types import MotorProfileData
from app.schemas.api import (
    HealthScoreResponse,
    MotorDetailResponse,
    MotorListItemResponse,
    MotorProfileResponse,
    TelemetryPageResponse,
    TelemetryPointResponse,
)
from app.schemas.telemetry import DEVICE_ID_PATTERN, AlarmState

router = APIRouter(prefix="/motors", tags=["motors"])

_DOWNSAMPLE_SECONDS: dict[str, int] = {
    "10s": 10,
    "30s": 30,
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
}

_ALARM_RANK: dict[str, int] = {
    "normal": 0,
    "warning": 1,
    "critical": 2,
}


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _telemetry_to_point(row: Telemetry) -> TelemetryPointResponse:
    return TelemetryPointResponse(
        id=row.id,
        device_id=row.device_id,
        ts=_as_utc(row.ts),
        state=row.state,
        alarm_state=row.alarm_state,
        measurements=row.measurements,
        anomaly_score=row.anomaly_score,
        received_at=_as_utc(row.received_at),
        sample_count=1,
    )


def _profile_to_response(profile: MotorProfile) -> MotorProfileResponse:
    return MotorProfileResponse(
        id=profile.id,
        motor_type=profile.motor_type,
        rated_voltage_v=profile.rated_voltage_v,
        rated_current_a=profile.rated_current_a,
        rated_frequency_hz=profile.rated_frequency_hz,
        rated_speed_rpm=profile.rated_speed_rpm,
        pole_count=profile.pole_count,
        duty_class=profile.duty_class,
        thresholds=profile.thresholds,
        created_at=_as_utc(profile.created_at),
    )


def _downsample_rows(
    device_id: str,
    rows: list[Telemetry],
    bucket_seconds: int,
) -> list[TelemetryPointResponse]:
    buckets: dict[int, list[Telemetry]] = {}
    for row in rows:
        epoch = _as_utc(row.ts).timestamp()
        bucket_epoch = int(math.floor(epoch / bucket_seconds) * bucket_seconds)
        buckets.setdefault(bucket_epoch, []).append(row)

    points: list[TelemetryPointResponse] = []
    for bucket_epoch in sorted(buckets.keys()):
        group = buckets[bucket_epoch]
        worst_alarm = max(
            (r.alarm_state for r in group),
            key=lambda a: _ALARM_RANK.get(a, 0),
        )
        last_state = group[-1].state

        numeric_values: dict[str, list[float]] = {}
        units: dict[str, str] = {}
        fallback_readings: dict[str, dict[str, Any]] = {}

        for row in group:
            for key, reading in row.measurements.items():
                if not isinstance(reading, dict):
                    continue
                unit = str(reading.get("unit", ""))
                units[key] = unit
                fallback_readings[key] = dict(reading)
                val = reading.get("value")
                if (
                    reading.get("status") == "ok"
                    and isinstance(val, (int, float))
                    and not isinstance(val, bool)
                ):
                    numeric_values.setdefault(key, []).append(float(val))

        aggregated_measurements: dict[str, Any] = {}
        for key, fallback in fallback_readings.items():
            vals = numeric_values.get(key)
            if vals:
                aggregated_measurements[key] = {
                    "value": round(sum(vals) / len(vals), 6),
                    "unit": units[key],
                    "status": "ok",
                }
            else:
                aggregated_measurements[key] = fallback

        points.append(
            TelemetryPointResponse(
                id=None,
                device_id=device_id,
                ts=datetime.fromtimestamp(bucket_epoch, tz=UTC),
                state=last_state,
                alarm_state=worst_alarm,
                measurements=aggregated_measurements,
                received_at=None,
                sample_count=len(group),
            )
        )
    return points


@router.get(
    "",
    response_model=list[MotorListItemResponse],
    summary="List monitored motors with latest status and telemetry snapshot",
)
def list_motors(
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    status_filter: Annotated[
        Literal["online", "offline", "unknown"] | None,
        Query(alias="status"),
    ] = None,
    alarm_state: Annotated[AlarmState | None, Query()] = None,
    plant: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[MotorListItemResponse]:
    """List motors permitted for the current user along with latest status."""
    stmt = select(Device)
    if not current_user.all_devices_access:
        if not current_user.permitted_device_ids:
            return []
        stmt = stmt.where(Device.device_id.in_(current_user.permitted_device_ids))

    if status_filter is not None:
        stmt = stmt.where(Device.status == status_filter)
    if alarm_state is not None:
        stmt = stmt.where(Device.alarm_state == alarm_state.value)
    if plant is not None:
        stmt = stmt.where(Device.plant == plant)

    devices = list(
        session.scalars(
            stmt.order_by(Device.device_id.asc()).offset(offset).limit(limit)
        ).all()
    )
    if not devices:
        return []

    device_ids = [d.device_id for d in devices]

    open_counts_rows = session.execute(
        select(Event.device_id, func.count(Event.id))
        .where(Event.device_id.in_(device_ids), Event.cleared_at.is_(None))
        .group_by(Event.device_id)
    ).all()
    open_counts: dict[str, int] = {str(dev_id): int(cnt) for dev_id, cnt in open_counts_rows}

    latest_ts_subq = (
        select(Telemetry.device_id, func.max(Telemetry.ts).label("max_ts"))
        .where(Telemetry.device_id.in_(device_ids))
        .group_by(Telemetry.device_id)
        .subquery()
    )
    latest_rows = session.scalars(
        select(Telemetry).join(
            latest_ts_subq,
            (Telemetry.device_id == latest_ts_subq.c.device_id)
            & (Telemetry.ts == latest_ts_subq.c.max_ts),
        )
    ).all()
    latest_by_device: dict[str, Telemetry] = {row.device_id: row for row in latest_rows}

    result: list[MotorListItemResponse] = []
    for dev in devices:
        latest = latest_by_device.get(dev.device_id)
        result.append(
            MotorListItemResponse(
                device_id=dev.device_id,
                motor_profile_id=dev.motor_profile_id,
                name=dev.name,
                plant=dev.plant,
                line=dev.line,
                machine=dev.machine,
                firmware_version=dev.firmware_version,
                status=dev.status,
                alarm_state=dev.alarm_state,
                last_seen_at=_as_utc(dev.last_seen_at) if dev.last_seen_at else None,
                open_events_count=open_counts.get(dev.device_id, 0),
                latest_telemetry=_telemetry_to_point(latest) if latest is not None else None,
            )
        )
    return result


@router.get(
    "/{device_id}",
    response_model=MotorDetailResponse,
    summary="Get motor details, bound profile, latest telemetry, and health score",
    description=(
        "Return full details for one permitted motor device, including the motor health "
        "decision-support indicator (not a diagnosis)."
    ),
)
def get_motor(
    device_id: Annotated[str, Path(pattern=DEVICE_ID_PATTERN)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> MotorDetailResponse:
    """Return full details for one permitted motor device."""
    if not current_user.can_access_device(device_id):
        raise ApiError(
            status.HTTP_403_FORBIDDEN,
            "device_access_denied",
            f"Access to device '{device_id}' is not permitted",
        )
    device = session.scalar(
        select(Device)
        .options(joinedload(Device.motor_profile))
        .where(Device.device_id == device_id)
    )
    if device is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "device_not_found",
            f"Device '{device_id}' was not found",
        )

    open_events_rows = list(
        session.scalars(
            select(Event)
            .where(Event.device_id == device_id, Event.cleared_at.is_(None))
            .order_by(Event.ts.desc())
        ).all()
    )
    open_count = len(open_events_rows)

    recent_rows = list(
        session.scalars(
            select(Telemetry)
            .where(Telemetry.device_id == device_id)
            .order_by(Telemetry.ts.desc(), Telemetry.id.desc())
            .limit(settings.health_score_window_size)
        ).all()
    )
    latest = recent_rows[0] if recent_rows else None

    profile_data = MotorProfileData.from_dict(
        {
            "id": device.motor_profile.id,
            "motor_type": device.motor_profile.motor_type,
            "rated_voltage_v": device.motor_profile.rated_voltage_v,
            "rated_current_a": device.motor_profile.rated_current_a,
            "rated_frequency_hz": device.motor_profile.rated_frequency_hz,
            "rated_speed_rpm": device.motor_profile.rated_speed_rpm,
            "pole_count": device.motor_profile.pole_count,
            "thresholds": device.motor_profile.thresholds,
        }
    )
    samples = [
        TelemetrySample(
            ts=_as_utc(row.ts),
            measurements=row.measurements,
            state=row.state,
        )
        for row in reversed(recent_rows)
    ]
    open_event_inputs = [
        OpenEventInput(
            category=ev.category,
            severity=ev.severity,
            code=ev.code,
            ts=_as_utc(ev.ts),
        )
        for ev in open_events_rows
    ]
    score_result = compute_motor_health_score(
        samples=samples,
        profile=profile_data,
        open_events=open_event_inputs,
        config=settings.build_health_score_config(),
    )

    return MotorDetailResponse(
        device_id=device.device_id,
        motor_profile_id=device.motor_profile_id,
        name=device.name,
        plant=device.plant,
        line=device.line,
        machine=device.machine,
        firmware_version=device.firmware_version,
        status=device.status,
        alarm_state=device.alarm_state,
        last_seen_at=_as_utc(device.last_seen_at) if device.last_seen_at else None,
        open_events_count=open_count,
        latest_telemetry=_telemetry_to_point(latest) if latest is not None else None,
        motor_profile=_profile_to_response(device.motor_profile),
        health_score=HealthScoreResponse(
            score=score_result.score,
            confidence=score_result.confidence,
            min_confidence=score_result.min_confidence,
            contributing_factors=score_result.contributing_factors,
            missing_inputs=score_result.missing_inputs,
        ),
    )


@router.get(
    "/{device_id}/telemetry",
    response_model=TelemetryPageResponse,
    summary="Query paginated (and optionally downsampled) motor telemetry",
)
def get_motor_telemetry(
    device_id: Annotated[str, Path(pattern=DEVICE_ID_PATTERN)],
    current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    from_ts: Annotated[datetime | None, Query(alias="from")] = None,
    to_ts: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Annotated[int | None, Query(ge=1)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    downsample: Annotated[
        Literal["10s", "30s", "1m", "5m", "15m", "1h"] | None,
        Query(),
    ] = None,
    order: Annotated[Literal["asc", "desc"], Query()] = "desc",
) -> TelemetryPageResponse:
    """Return paginated telemetry history for a permitted device with enforced max limit."""
    effective_limit = settings.telemetry_default_limit if limit is None else limit
    if effective_limit > settings.telemetry_max_limit:
        raise ApiError(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "validation_error",
            f"limit must be <= {settings.telemetry_max_limit}",
            details={"max_limit": settings.telemetry_max_limit, "requested": effective_limit},
        )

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

    if downsample is not None:
        bucket_seconds = _DOWNSAMPLE_SECONDS[downsample]
        raw_rows = list(
            session.scalars(
                select(Telemetry).where(*filters).order_by(Telemetry.ts.asc())
            ).all()
        )
        points = _downsample_rows(device_id, raw_rows, bucket_seconds)
        if order == "desc":
            points.reverse()
        total = len(points)
        page_items = points[offset : offset + effective_limit]
        return TelemetryPageResponse(
            device_id=device_id,
            downsample=downsample,
            items=page_items,
            total=total,
            limit=effective_limit,
            offset=offset,
            has_more=(offset + len(page_items)) < total,
        )

    total = int(
        session.scalar(select(func.count(Telemetry.id)).where(*filters)) or 0
    )
    order_clause = Telemetry.ts.asc() if order == "asc" else Telemetry.ts.desc()
    rows = list(
        session.scalars(
            select(Telemetry)
            .where(*filters)
            .order_by(order_clause, Telemetry.id.asc() if order == "asc" else Telemetry.id.desc())
            .offset(offset)
            .limit(effective_limit)
        ).all()
    )
    items = [_telemetry_to_point(row) for row in rows]
    return TelemetryPageResponse(
        device_id=device_id,
        downsample=None,
        items=items,
        total=total,
        limit=effective_limit,
        offset=offset,
        has_more=(offset + len(items)) < total,
    )

