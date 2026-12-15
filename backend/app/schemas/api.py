"""Pydantic v2 schemas for MotorGuard AI REST API v1."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    model_validator,
)

from app.core.security import UserRole
from app.schemas.telemetry import (
    DEVICE_ID_PATTERN,
    MEASUREMENT_UNITS,
    MOTOR_PROFILE_ID_PATTERN,
    MeasurementKey,
    MeasurementUnit,
)

USERNAME_PATTERN = r"^[a-zA-Z0-9_.-]{3,64}$"


def _validate_finite_float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("must be a finite number")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError("must be finite")
    return fval


def _validate_positive_finite_float(value: Any) -> float:
    fval = _validate_finite_float(value)
    if fval <= 0.0:
        raise ValueError("must be > 0")
    return fval


def _validate_optional_finite_float(value: Any) -> float | None:
    if value is None:
        return None
    return _validate_finite_float(value)


StrictFiniteFloat = Annotated[
    StrictInt | StrictFloat, BeforeValidator(_validate_finite_float)
]
OptionalFiniteFloat = Annotated[
    StrictInt | StrictFloat | None, BeforeValidator(_validate_optional_finite_float)
]
StrictPositiveFloat = Annotated[
    StrictInt | StrictFloat, BeforeValidator(_validate_positive_finite_float)
]


class UserSummary(BaseModel):
    """Public user representation (never exposes password_hash)."""

    id: int
    username: str
    role: UserRole
    is_active: bool
    all_devices_access: bool
    permitted_device_ids: list[str]


class LoginRequest(BaseModel):
    """Credentials payload for POST /api/v1/auth/login."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class RefreshRequest(BaseModel):
    """Refresh token payload for POST /api/v1/auth/refresh."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    """Optional refresh token revocation payload for POST /api/v1/auth/logout."""

    model_config = ConfigDict(extra="forbid")

    refresh_token: str | None = Field(default=None, min_length=1)


class TokenResponse(BaseModel):
    """Issued JWT access + refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserSummary


class CreateUserRequest(BaseModel):
    """Admin-only user creation payload."""

    model_config = ConfigDict(extra="forbid")

    username: str = Field(pattern=USERNAME_PATTERN)
    password: str = Field(min_length=8, max_length=256)
    role: UserRole
    is_active: bool = True
    permitted_device_ids: list[Annotated[str, Field(pattern=DEVICE_ID_PATTERN)]] | None = None


class UpdateUserRequest(BaseModel):
    """Admin-only user update payload."""

    model_config = ConfigDict(extra="forbid")

    role: UserRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=256)
    all_devices_access: bool | None = None
    permitted_device_ids: list[Annotated[str, Field(pattern=DEVICE_ID_PATTERN)]] | None = None

    @model_validator(mode="after")
    def _require_non_empty_update(self) -> UpdateUserRequest:
        if (
            self.role is None
            and self.is_active is None
            and self.password is None
            and self.all_devices_access is None
            and self.permitted_device_ids is None
        ):
            raise ValueError("At least one field must be provided for user update")
        return self


class UserListResponse(BaseModel):
    """Paginated list of users."""

    items: list[UserSummary]
    total: int
    limit: int
    offset: int
    has_more: bool


class ThresholdEntrySchema(BaseModel):
    """Validated advisory threshold bounds for a single telemetry channel."""

    model_config = ConfigDict(extra="forbid")

    unit: MeasurementUnit
    warn_min: OptionalFiniteFloat = None
    warn_max: OptionalFiniteFloat = None
    critical_min: OptionalFiniteFloat = None
    critical_max: OptionalFiniteFloat = None
    clear_min: OptionalFiniteFloat = None
    clear_max: OptionalFiniteFloat = None
    hysteresis: OptionalFiniteFloat = None
    label: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _validate_warn_inside_critical(self) -> ThresholdEntrySchema:
        if (
            self.critical_min is not None
            and self.warn_min is not None
            and not (self.critical_min < self.warn_min)
        ):
            raise ValueError("warn_min must be strictly greater than critical_min")

        if (
            self.warn_max is not None
            and self.critical_max is not None
            and not (self.warn_max < self.critical_max)
        ):
            raise ValueError("warn_max must be strictly less than critical_max")

        if (
            self.warn_min is not None
            and self.warn_max is not None
            and not (self.warn_min < self.warn_max)
        ):
            raise ValueError("warn_min must be strictly less than warn_max")

        if (
            self.critical_min is not None
            and self.critical_max is not None
            and not (self.critical_min < self.critical_max)
        ):
            raise ValueError("critical_min must be strictly less than critical_max")

        if (
            self.critical_min is not None
            and self.warn_max is not None
            and not (self.critical_min < self.warn_max)
        ):
            raise ValueError("warn_max must be strictly greater than critical_min")

        if (
            self.warn_min is not None
            and self.critical_max is not None
            and not (self.warn_min < self.critical_max)
        ):
            raise ValueError("warn_min must be strictly less than critical_max")

        if (
            self.clear_min is not None
            and self.clear_max is not None
            and not (self.clear_min < self.clear_max)
        ):
            raise ValueError("clear_min must be strictly less than clear_max")

        if self.hysteresis is not None and self.hysteresis < 0.0:
            raise ValueError("hysteresis must be >= 0")

        return self


class ProfileUpdateRequest(BaseModel):
    """Engineer+ update payload for motor profile parameters and thresholds."""

    model_config = ConfigDict(extra="forbid")

    motor_type: Literal["single_phase", "three_phase"] | None = None
    rated_voltage_v: StrictPositiveFloat | None = None
    rated_current_a: StrictPositiveFloat | None = None
    rated_frequency_hz: StrictPositiveFloat | None = None
    rated_speed_rpm: StrictPositiveFloat | None = None
    pole_count: int | None = Field(default=None, ge=2, le=24)
    duty_class: str | None = Field(default=None, min_length=1, max_length=32)
    thresholds: dict[MeasurementKey, ThresholdEntrySchema] | None = None
    thresholds_label: str | None = Field(default=None, max_length=128)

    @model_validator(mode="after")
    def _validate_profile_update(self) -> ProfileUpdateRequest:
        if (
            self.motor_type is None
            and self.rated_voltage_v is None
            and self.rated_current_a is None
            and self.rated_frequency_hz is None
            and self.rated_speed_rpm is None
            and self.pole_count is None
            and self.duty_class is None
            and self.thresholds is None
            and self.thresholds_label is None
        ):
            raise ValueError("At least one field must be provided for profile update")

        if self.thresholds is not None:
            if len(self.thresholds) == 0:
                raise ValueError("thresholds must not be empty when provided")
            for channel_key, entry in self.thresholds.items():
                expected_unit = MEASUREMENT_UNITS[channel_key]
                if entry.unit != expected_unit:
                    raise ValueError(
                        f"Threshold '{channel_key.value}' requires unit "
                        f"'{expected_unit.value}', got '{entry.unit.value}'"
                    )
        return self


class MotorProfileResponse(BaseModel):
    """Motor profile response payload."""

    id: str = Field(pattern=MOTOR_PROFILE_ID_PATTERN)
    motor_type: str
    rated_voltage_v: float
    rated_current_a: float
    rated_frequency_hz: float
    rated_speed_rpm: float
    pole_count: int
    duty_class: str
    thresholds: dict[str, Any]
    created_at: datetime


class TelemetryPointResponse(BaseModel):
    """Single raw or downsampled telemetry record."""

    id: int | None = None
    device_id: str
    ts: datetime
    state: str
    alarm_state: str
    measurements: dict[str, Any]
    anomaly_score: float | None = Field(default=None, ge=0.0, le=1.0)
    received_at: datetime | None = None
    sample_count: int = 1


class MotorListItemResponse(BaseModel):
    """Monitored motor summary with latest operational & alarm status."""

    device_id: str
    motor_profile_id: str
    name: str
    plant: str
    line: str
    machine: str
    firmware_version: str
    status: str
    alarm_state: str
    last_seen_at: datetime | None
    open_events_count: int
    latest_telemetry: TelemetryPointResponse | None


class HealthScoreResponse(BaseModel):
    """Decision-support indicator summarizing recent motor health (not a diagnosis)."""

    score: float = Field(ge=0.0, le=100.0)
    confidence: float = Field(ge=0.0, le=1.0)
    min_confidence: float = Field(ge=0.0, le=1.0)
    contributing_factors: list[str]
    missing_inputs: list[str]
    label: str = "decision-support indicator"


class MotorDetailResponse(MotorListItemResponse):
    """Detailed motor response including its bound motor profile and health score."""

    motor_profile: MotorProfileResponse
    health_score: HealthScoreResponse


class TelemetryPageResponse(BaseModel):
    """Paginated telemetry query response."""

    device_id: str
    downsample: str | None = None
    items: list[TelemetryPointResponse]
    total: int
    limit: int
    offset: int
    has_more: bool


class EventResponse(BaseModel):
    """Advisory event record."""

    id: int
    device_id: str
    ts: datetime
    category: str
    severity: str
    code: str
    message: str
    details: dict[str, Any]
    cleared_at: datetime | None
    acknowledged_by: int | None
    acknowledged_at: datetime | None
    reset_by: int | None
    reset_at: datetime | None


class EventPageResponse(BaseModel):
    """Paginated event list response."""

    items: list[EventResponse]
    total: int
    limit: int
    offset: int
    has_more: bool


class EventActionRequest(BaseModel):
    """Optional operator/engineer note when acknowledging or recording a reset."""

    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=500)


class AuditLogResponse(BaseModel):
    """Immutable audit log entry."""

    id: int
    ts: datetime
    user_id: int | None
    action: str
    target: str
    details: dict[str, Any]


class AuditLogPageResponse(BaseModel):
    """Paginated audit log response."""

    items: list[AuditLogResponse]
    total: int
    limit: int
    offset: int
    has_more: bool

