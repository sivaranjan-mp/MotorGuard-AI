"""Pydantic v2 telemetry data contract matching contracts/telemetry.schema.json."""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

DEVICE_ID_PATTERN = r"^MG-DEV-[0-9]{3}$"
MOTOR_PROFILE_ID_PATTERN = r"^MG-MOTOR-[0-9]{3}$"
TIMESTAMP_UTC_Z_PATTERN = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z$"
SEMVER_PATTERN = (
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)

_TIMESTAMP_UTC_Z_RE = re.compile(TIMESTAMP_UTC_Z_PATTERN)


class MotorState(StrEnum):
    """Reported operating state of the monitored motor."""

    RUNNING = "running"
    STOPPED = "stopped"
    STARTING = "starting"
    TRIPPED = "tripped"
    UNKNOWN = "unknown"


class AlarmState(StrEnum):
    """Advisory alarm severity state."""

    NORMAL = "normal"
    WARNING = "warning"
    CRITICAL = "critical"


class MeasurementStatus(StrEnum):
    """Sensor reading validity status."""

    OK = "ok"
    FAULT = "fault"
    MISSING = "missing"


class MeasurementUnit(StrEnum):
    """Allowed physical units for telemetry measurements."""

    CELSIUS = "C"
    RPM = "rpm"
    HERTZ = "Hz"
    VOLT = "V"
    AMPERE = "A"
    G = "g"
    DIMENSIONLESS = ""


class MeasurementKey(StrEnum):
    """Allowed telemetry measurement channel keys."""

    TEMPERATURE_C = "temperature_c"
    RPM = "rpm"
    FREQUENCY_HZ = "frequency_hz"
    VOLTAGE_V = "voltage_v"
    CURRENT_A = "current_a"
    VOLTAGE_V_L1 = "voltage_v_l1"
    VOLTAGE_V_L2 = "voltage_v_l2"
    VOLTAGE_V_L3 = "voltage_v_l3"
    CURRENT_A_L1 = "current_a_l1"
    CURRENT_A_L2 = "current_a_l2"
    CURRENT_A_L3 = "current_a_l3"
    VIBRATION_RMS_G = "vibration_rms_g"
    VIBRATION_PEAK_G = "vibration_peak_g"
    VIBRATION_CREST_FACTOR = "vibration_crest_factor"
    VIBRATION_KURTOSIS = "vibration_kurtosis"


MEASUREMENT_UNITS: dict[MeasurementKey, MeasurementUnit] = {
    MeasurementKey.TEMPERATURE_C: MeasurementUnit.CELSIUS,
    MeasurementKey.RPM: MeasurementUnit.RPM,
    MeasurementKey.FREQUENCY_HZ: MeasurementUnit.HERTZ,
    MeasurementKey.VOLTAGE_V: MeasurementUnit.VOLT,
    MeasurementKey.CURRENT_A: MeasurementUnit.AMPERE,
    MeasurementKey.VOLTAGE_V_L1: MeasurementUnit.VOLT,
    MeasurementKey.VOLTAGE_V_L2: MeasurementUnit.VOLT,
    MeasurementKey.VOLTAGE_V_L3: MeasurementUnit.VOLT,
    MeasurementKey.CURRENT_A_L1: MeasurementUnit.AMPERE,
    MeasurementKey.CURRENT_A_L2: MeasurementUnit.AMPERE,
    MeasurementKey.CURRENT_A_L3: MeasurementUnit.AMPERE,
    MeasurementKey.VIBRATION_RMS_G: MeasurementUnit.G,
    MeasurementKey.VIBRATION_PEAK_G: MeasurementUnit.G,
    MeasurementKey.VIBRATION_CREST_FACTOR: MeasurementUnit.DIMENSIONLESS,
    MeasurementKey.VIBRATION_KURTOSIS: MeasurementUnit.DIMENSIONLESS,
}


def _require_str(value: Any) -> str:
    """Ensure input is a plain string before enum or pattern validation."""
    if not isinstance(value, str):
        raise ValueError("must be a string")
    return value


def _validate_utc_z_timestamp(value: Any) -> datetime:
    """Validate an ISO 8601 UTC timestamp string ending in 'Z' (or UTC datetime)."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(value):
            raise ValueError("timestamp datetime must be timezone-aware UTC")
        return value
    if not isinstance(value, str):
        raise ValueError("timestamp must be an ISO 8601 UTC string ending in 'Z'")
    if _TIMESTAMP_UTC_Z_RE.fullmatch(value) is None:
        raise ValueError("timestamp must be ISO 8601 UTC ending in 'Z'")
    # Python 3.11 datetime.fromisoformat supports up to microsecond precision cleanly;
    # truncate any sub-microsecond digits solely for calendar validation.
    base, _, frac = value[:-1].partition(".")
    normalized = f"{base}.{frac[:6]}+00:00" if frac else f"{base}+00:00"
    return datetime.fromisoformat(normalized)


def _validate_finite_number_or_none(value: Any) -> int | float | None:
    """Reject booleans, strings, and non-finite floats (NaN/Inf)."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("value must be a finite JSON number or null")
    if not math.isfinite(float(value)):
        raise ValueError("value must be finite")
    return value


StrictTimestamp = Annotated[datetime, BeforeValidator(_validate_utc_z_timestamp)]
StrictMeasurementValue = Annotated[
    StrictInt | StrictFloat | None,
    BeforeValidator(_validate_finite_number_or_none),
]


class MeasurementReading(BaseModel):
    """Single sensor measurement reading with value, fixed unit, and sensor status."""

    model_config = ConfigDict(extra="forbid")

    value: StrictMeasurementValue
    unit: Annotated[MeasurementUnit, BeforeValidator(_require_str)]
    status: Annotated[MeasurementStatus, BeforeValidator(_require_str)]

    @model_validator(mode="after")
    def _validate_value_against_status(self) -> MeasurementReading:
        if self.status == MeasurementStatus.OK and self.value is None:
            raise ValueError("value must be a number when status is 'ok'")
        if (
            self.status in (MeasurementStatus.FAULT, MeasurementStatus.MISSING)
            and self.value is not None
        ):
            raise ValueError("value must be null when status is 'fault' or 'missing'")
        return self


class TelemetryPayload(BaseModel):
    """Top-level v1.0 telemetry payload matching contracts/telemetry.schema.json."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Annotated[Literal["1.0"], BeforeValidator(_require_str)]
    device_id: StrictStr = Field(pattern=DEVICE_ID_PATTERN)
    motor_profile_id: StrictStr = Field(pattern=MOTOR_PROFILE_ID_PATTERN)
    timestamp: StrictTimestamp
    state: Annotated[MotorState, BeforeValidator(_require_str)]
    firmware_version: StrictStr = Field(pattern=SEMVER_PATTERN)
    alarm_state: Annotated[AlarmState, BeforeValidator(_require_str)]
    measurements: dict[
        Annotated[MeasurementKey, BeforeValidator(_require_str)],
        MeasurementReading,
    ] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_measurement_units(self) -> TelemetryPayload:
        for key, reading in self.measurements.items():
            expected_unit = MEASUREMENT_UNITS[key]
            if reading.unit != expected_unit:
                raise ValueError(
                    f"measurement '{key.value}' requires unit '{expected_unit.value}', "
                    f"got '{reading.unit.value}'"
                )
        return self
