"""Motor profile viewing and engineer+ threshold editing endpoints."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.core.audit import write_audit_log
from app.core.errors import ApiError
from app.core.security import UserRole
from app.db.models import MotorProfile
from app.db.session import get_db_session
from app.schemas.api import MotorProfileResponse, ProfileUpdateRequest
from app.schemas.telemetry import MOTOR_PROFILE_ID_PATTERN

router = APIRouter(prefix="/profiles", tags=["profiles"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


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


@router.get(
    "",
    response_model=list[MotorProfileResponse],
    summary="List motor profiles",
)
def list_profiles(
    _current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> list[MotorProfileResponse]:
    """Return all configured motor profiles ordered by ID."""
    rows = list(session.scalars(select(MotorProfile).order_by(MotorProfile.id.asc())).all())
    return [_profile_to_response(row) for row in rows]


@router.get(
    "/{profile_id}",
    response_model=MotorProfileResponse,
    summary="Get a motor profile and its advisory thresholds",
)
def get_profile(
    profile_id: Annotated[str, Path(pattern=MOTOR_PROFILE_ID_PATTERN)],
    _current_user: Annotated[CurrentUser, Depends(get_current_user)],
    session: Annotated[Session, Depends(get_db_session)],
) -> MotorProfileResponse:
    """Return one motor profile by ID."""
    profile = session.get(MotorProfile, profile_id)
    if profile is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "profile_not_found",
            f"Motor profile '{profile_id}' was not found",
        )
    return _profile_to_response(profile)


@router.put(
    "/{profile_id}",
    response_model=MotorProfileResponse,
    summary="Update motor profile parameters and advisory thresholds (engineer+)",
)
def update_profile(
    profile_id: Annotated[str, Path(pattern=MOTOR_PROFILE_ID_PATTERN)],
    payload: ProfileUpdateRequest,
    current_user: Annotated[
        CurrentUser,
        Depends(require_roles(UserRole.ADMIN, UserRole.ENGINEER)),
    ],
    session: Annotated[Session, Depends(get_db_session)],
) -> MotorProfileResponse:
    """Update motor profile nameplate parameters or validated thresholds (warn inside critical)."""
    profile = session.get(MotorProfile, profile_id)
    if profile is None:
        raise ApiError(
            status.HTTP_404_NOT_FOUND,
            "profile_not_found",
            f"Motor profile '{profile_id}' was not found",
        )

    before_snapshot: dict[str, Any] = {
        "motor_type": profile.motor_type,
        "rated_voltage_v": profile.rated_voltage_v,
        "rated_current_a": profile.rated_current_a,
        "rated_frequency_hz": profile.rated_frequency_hz,
        "rated_speed_rpm": profile.rated_speed_rpm,
        "pole_count": profile.pole_count,
        "duty_class": profile.duty_class,
        "thresholds": profile.thresholds,
    }

    if payload.motor_type is not None:
        profile.motor_type = payload.motor_type
    if payload.rated_voltage_v is not None:
        profile.rated_voltage_v = float(payload.rated_voltage_v)
    if payload.rated_current_a is not None:
        profile.rated_current_a = float(payload.rated_current_a)
    if payload.rated_frequency_hz is not None:
        profile.rated_frequency_hz = float(payload.rated_frequency_hz)
    if payload.rated_speed_rpm is not None:
        profile.rated_speed_rpm = float(payload.rated_speed_rpm)
    if payload.pole_count is not None:
        profile.pole_count = payload.pole_count
    if payload.duty_class is not None:
        profile.duty_class = payload.duty_class

    if payload.thresholds is not None:
        new_thresholds: dict[str, Any] = {}
        existing_label = profile.thresholds.get("label")
        if payload.thresholds_label is not None:
            new_thresholds["label"] = payload.thresholds_label
        elif isinstance(existing_label, str):
            new_thresholds["label"] = existing_label

        for channel_key, entry in payload.thresholds.items():
            entry_dict: dict[str, Any] = {
                "unit": entry.unit.value,
                "warn_min": entry.warn_min,
                "warn_max": entry.warn_max,
                "critical_min": entry.critical_min,
                "critical_max": entry.critical_max,
            }
            if entry.clear_min is not None:
                entry_dict["clear_min"] = entry.clear_min
            if entry.clear_max is not None:
                entry_dict["clear_max"] = entry.clear_max
            if entry.hysteresis is not None:
                entry_dict["hysteresis"] = entry.hysteresis
            if entry.label is not None:
                entry_dict["label"] = entry.label
            new_thresholds[channel_key.value] = entry_dict
        profile.thresholds = new_thresholds
    elif payload.thresholds_label is not None:
        profile.thresholds = {**profile.thresholds, "label": payload.thresholds_label}

    after_snapshot: dict[str, Any] = {
        "motor_type": profile.motor_type,
        "rated_voltage_v": profile.rated_voltage_v,
        "rated_current_a": profile.rated_current_a,
        "rated_frequency_hz": profile.rated_frequency_hz,
        "rated_speed_rpm": profile.rated_speed_rpm,
        "pole_count": profile.pole_count,
        "duty_class": profile.duty_class,
        "thresholds": profile.thresholds,
    }

    write_audit_log(
        session,
        user_id=current_user.user.id,
        action="profile.update",
        target=f"profile:{profile.id}",
        details={"before": before_snapshot, "after": after_snapshot},
    )
    session.commit()
    session.refresh(profile)
    return _profile_to_response(profile)

