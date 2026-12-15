"""Pure data structures for the MotorGuard AI rules engine (zero DB coupling)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from app.schemas.telemetry import AlarmState


class EventCategory(StrEnum):
    """Supported event categories matching the events table CHECK constraint."""

    MOTOR_FAULT = "motor_fault"
    SENSOR_FAULT = "sensor_fault"
    SYSTEM = "system"


class EventSeverity(StrEnum):
    """Supported event severities matching the events table CHECK constraint."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


_SEVERITY_RANK: dict[EventSeverity, int] = {
    EventSeverity.INFO: 0,
    EventSeverity.WARNING: 1,
    EventSeverity.CRITICAL: 2,
}


def severity_rank(severity: EventSeverity) -> int:
    """Return numeric ordering rank for severity comparison."""
    return _SEVERITY_RANK[severity]


@dataclass(frozen=True, slots=True)
class ThresholdLimits:
    """Warning/critical bounds and optional explicit hysteresis for one channel."""

    unit: str
    warn_min: float | None = None
    warn_max: float | None = None
    critical_min: float | None = None
    critical_max: float | None = None
    clear_min: float | None = None
    clear_max: float | None = None
    hysteresis: float | None = None


@dataclass(frozen=True, slots=True)
class MotorProfileData:
    """Pure in-memory representation of a motor profile."""

    id: str
    motor_type: Literal["single_phase", "three_phase"]
    rated_voltage_v: float
    rated_current_a: float
    rated_frequency_hz: float
    rated_speed_rpm: float
    pole_count: int
    thresholds: dict[str, ThresholdLimits]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MotorProfileData:
        """Build MotorProfileData from a plain dict or ORM thresholds JSONB payload."""
        raw_thresholds = data.get("thresholds", {})
        parsed_thresholds: dict[str, ThresholdLimits] = {}
        for key, entry in raw_thresholds.items():
            if key == "label" or not isinstance(entry, dict):
                continue
            parsed_thresholds[key] = ThresholdLimits(
                unit=str(entry.get("unit", "")),
                warn_min=_opt_float(entry.get("warn_min")),
                warn_max=_opt_float(entry.get("warn_max")),
                critical_min=_opt_float(entry.get("critical_min")),
                critical_max=_opt_float(entry.get("critical_max")),
                clear_min=_opt_float(entry.get("clear_min")),
                clear_max=_opt_float(entry.get("clear_max")),
                hysteresis=_opt_float(entry.get("hysteresis")),
            )

        motor_type = str(data["motor_type"])
        if motor_type not in ("single_phase", "three_phase"):
            raise ValueError(f"Unsupported motor_type: {motor_type}")
        typed_motor_type: Literal["single_phase", "three_phase"] = (
            "single_phase" if motor_type == "single_phase" else "three_phase"
        )

        return cls(
            id=str(data["id"]),
            motor_type=typed_motor_type,
            rated_voltage_v=float(data["rated_voltage_v"]),
            rated_current_a=float(data["rated_current_a"]),
            rated_frequency_hz=float(data["rated_frequency_hz"]),
            rated_speed_rpm=float(data["rated_speed_rpm"]),
            pole_count=int(data["pole_count"]),
            thresholds=parsed_thresholds,
        )


def _opt_float(val: Any) -> float | None:
    return float(val) if val is not None else None


@dataclass(frozen=True, slots=True)
class RuleSignal:
    """Single-sample rule evaluation output before debounce/hysteresis state update."""

    code: str
    category: EventCategory
    trigger_severity: EventSeverity | None
    clear_met: bool
    message: str
    details: dict[str, Any]
    channel: str | None = None


@dataclass(frozen=True, slots=True)
class ConditionTracker:
    """Per-condition debounce and open-event tracking state."""

    consecutive_triggers: int = 0
    consecutive_critical: int = 0
    consecutive_clears: int = 0
    is_open: bool = False
    open_severity: EventSeverity | None = None
    open_category: EventCategory | None = None


@dataclass(slots=True)
class RuleEvaluationState:
    """Per-device state carried across successive telemetry evaluations."""

    temp_history: deque[tuple[datetime, float]] = field(default_factory=deque)
    last_valid: dict[str, tuple[datetime, float]] = field(default_factory=dict)
    rpm_current_history: deque[tuple[float, float]] = field(default_factory=deque)
    conditions: dict[str, ConditionTracker] = field(default_factory=dict)

    def clone(self) -> RuleEvaluationState:
        """Return an independent shallow copy of all mutable containers."""
        return RuleEvaluationState(
            temp_history=deque(self.temp_history),
            last_valid=dict(self.last_valid),
            rpm_current_history=deque(self.rpm_current_history),
            conditions=dict(self.conditions),
        )


@dataclass(frozen=True, slots=True)
class RuleTransition:
    """Event lifecycle transition emitted when an event opens, escalates, or clears."""

    action: Literal["open", "escalate", "clear"]
    code: str
    category: EventCategory
    severity: EventSeverity
    message: str
    details: dict[str, Any]
    ts: datetime


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Complete output of evaluating one telemetry message against a motor profile."""

    alarm_state: AlarmState
    transitions: list[RuleTransition]
    faulty_channels: frozenset[str]
    signals: list[RuleSignal]
    next_state: RuleEvaluationState
