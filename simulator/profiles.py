"""Motor profile definitions and threshold evaluation for the simulator."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from simulator.contract import AlarmState

MotorType = Literal["single_phase", "three_phase"]


@dataclass(frozen=True, slots=True)
class ThresholdSpec:
    """Warning and critical bounds for a single measurement channel."""

    unit: str
    warn_min: float | None = None
    warn_max: float | None = None
    critical_min: float | None = None
    critical_max: float | None = None


@dataclass(frozen=True, slots=True)
class MotorProfileSpec:
    """Rated nameplate parameters and advisory thresholds for a simulated motor."""

    id: str
    motor_type: MotorType
    rated_voltage_v: float
    rated_current_a: float
    rated_frequency_hz: float
    rated_speed_rpm: float
    pole_count: int
    duty_class: str
    thresholds: dict[str, ThresholdSpec]

    @property
    def synchronous_rpm(self) -> float:
        """Compute synchronous speed in RPM from rated frequency and pole count."""
        return (120.0 * self.rated_frequency_hz) / float(self.pole_count)


def _t(
    unit: str,
    *,
    warn_min: float | None = None,
    warn_max: float | None = None,
    critical_min: float | None = None,
    critical_max: float | None = None,
) -> ThresholdSpec:
    return ThresholdSpec(
        unit=unit,
        warn_min=warn_min,
        warn_max=warn_max,
        critical_min=critical_min,
        critical_max=critical_max,
    )


DEFAULT_PROFILES: dict[str, MotorProfileSpec] = {
    "MG-MOTOR-001": MotorProfileSpec(
        id="MG-MOTOR-001",
        motor_type="single_phase",
        rated_voltage_v=230.0,
        rated_current_a=4.5,
        rated_frequency_hz=50.0,
        rated_speed_rpm=1440.0,
        pole_count=4,
        duty_class="S1",
        thresholds={
            "temperature_c": _t("C", warn_max=70.0, critical_max=85.0),
            "rpm": _t(
                "rpm", warn_min=1360.0, warn_max=1500.0, critical_min=1280.0, critical_max=1550.0
            ),
            "frequency_hz": _t(
                "Hz", warn_min=48.5, warn_max=51.5, critical_min=47.0, critical_max=53.0
            ),
            "voltage_v": _t(
                "V", warn_min=207.0, warn_max=253.0, critical_min=195.0, critical_max=260.0
            ),
            "current_a": _t("A", warn_max=4.95, critical_max=5.6),
            "vibration_rms_g": _t("g", warn_max=0.45, critical_max=0.80),
            "vibration_peak_g": _t("g", warn_max=1.50, critical_max=2.50),
            "vibration_crest_factor": _t("", warn_max=4.0, critical_max=5.5),
            "vibration_kurtosis": _t("", warn_max=4.5, critical_max=6.0),
        },
    ),
    "MG-MOTOR-002": MotorProfileSpec(
        id="MG-MOTOR-002",
        motor_type="three_phase",
        rated_voltage_v=400.0,
        rated_current_a=11.5,
        rated_frequency_hz=50.0,
        rated_speed_rpm=1470.0,
        pole_count=4,
        duty_class="S1",
        thresholds={
            "temperature_c": _t("C", warn_max=75.0, critical_max=90.0),
            "rpm": _t(
                "rpm", warn_min=1400.0, warn_max=1510.0, critical_min=1330.0, critical_max=1560.0
            ),
            "frequency_hz": _t(
                "Hz", warn_min=48.5, warn_max=51.5, critical_min=47.0, critical_max=53.0
            ),
            "voltage_v_l1": _t(
                "V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
            ),
            "voltage_v_l2": _t(
                "V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
            ),
            "voltage_v_l3": _t(
                "V", warn_min=360.0, warn_max=440.0, critical_min=340.0, critical_max=460.0
            ),
            "current_a_l1": _t("A", warn_max=12.6, critical_max=14.4),
            "current_a_l2": _t("A", warn_max=12.6, critical_max=14.4),
            "current_a_l3": _t("A", warn_max=12.6, critical_max=14.4),
            "vibration_rms_g": _t("g", warn_max=0.45, critical_max=0.80),
            "vibration_peak_g": _t("g", warn_max=1.50, critical_max=2.50),
            "vibration_crest_factor": _t("", warn_max=4.0, critical_max=5.5),
            "vibration_kurtosis": _t("", warn_max=4.5, critical_max=6.0),
        },
    ),
}


def _parse_profile_dict(raw: dict[str, Any]) -> MotorProfileSpec:
    thresholds_raw = raw.get("thresholds", {})
    thresholds: dict[str, ThresholdSpec] = {}
    for key, entry in thresholds_raw.items():
        if key == "label" or not isinstance(entry, dict):
            continue
        thresholds[key] = ThresholdSpec(
            unit=str(entry.get("unit", "")),
            warn_min=entry.get("warn_min"),
            warn_max=entry.get("warn_max"),
            critical_min=entry.get("critical_min"),
            critical_max=entry.get("critical_max"),
        )
    motor_type = raw["motor_type"]
    if motor_type not in ("single_phase", "three_phase"):
        raise ValueError(f"Unsupported motor_type '{motor_type}' in profile '{raw.get('id')}'")
    return MotorProfileSpec(
        id=str(raw["id"]),
        motor_type=motor_type,
        rated_voltage_v=float(raw["rated_voltage_v"]),
        rated_current_a=float(raw["rated_current_a"]),
        rated_frequency_hz=float(raw["rated_frequency_hz"]),
        rated_speed_rpm=float(raw["rated_speed_rpm"]),
        pole_count=int(raw["pole_count"]),
        duty_class=str(raw.get("duty_class", "S1")),
        thresholds=thresholds,
    )


def load_profiles(profiles_file: Path | None = None) -> dict[str, MotorProfileSpec]:
    """Load default profiles and optionally merge profiles from a JSON file."""
    profiles = dict(DEFAULT_PROFILES)
    if profiles_file is None:
        return profiles
    with profiles_file.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    items = data.get("profiles", data) if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("profiles file must be a JSON array or {'profiles': [...]}")
    for item in items:
        spec = _parse_profile_dict(item)
        profiles[spec.id] = spec
    return profiles


def evaluate_alarm_state(
    profile: MotorProfileSpec,
    measurements: dict[str, dict[str, Any]],
) -> AlarmState:
    """Derive advisory alarm_state from threshold crossings and sensor faults."""
    worst = AlarmState.NORMAL
    for key, reading in measurements.items():
        status = reading.get("status")
        if status in ("fault", "missing"):
            if worst == AlarmState.NORMAL:
                worst = AlarmState.WARNING
            continue
        value = reading.get("value")
        spec = profile.thresholds.get(key)
        if value is None or spec is None:
            continue
        num = float(value)
        if (spec.critical_min is not None and num <= spec.critical_min) or (
            spec.critical_max is not None and num >= spec.critical_max
        ):
            return AlarmState.CRITICAL
        if (spec.warn_min is not None and num <= spec.warn_min) or (
            spec.warn_max is not None and num >= spec.warn_max
        ):
            worst = AlarmState.WARNING
    return worst
