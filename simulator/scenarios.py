"""Deterministic scenario generators and Pydantic-validated telemetry assembly."""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

import numpy as np

from simulator.contract import (
    DEVICE_ID_PATTERN,
    MEASUREMENT_UNITS,
    MOTOR_PROFILE_ID_PATTERN,
    SEMVER_PATTERN,
    AlarmState,
    MeasurementKey,
    MeasurementStatus,
    MotorState,
    TelemetryPayload,
)
from simulator.profiles import MotorProfileSpec, evaluate_alarm_state
from simulator.vibration import simulate_vibration_features

_DEVICE_ID_RE = re.compile(DEVICE_ID_PATTERN)
_PROFILE_ID_RE = re.compile(MOTOR_PROFILE_ID_PATTERN)
_SEMVER_RE = re.compile(SEMVER_PATTERN)

DEFAULT_START_TIME = datetime(2026, 12, 12, 0, 0, 0, tzinfo=UTC)


class ScenarioName(StrEnum):
    """Supported simulation scenarios."""

    NORMAL = "normal"
    OVERHEATING = "overheating"
    BEARING_WEAR = "bearing_wear"
    OVERLOAD = "overload"
    SENSOR_DISCONNECT = "sensor_disconnect"
    RPM_STUCK = "rpm_stuck"
    VOLTAGE_SAG = "voltage_sag"
    PHASE_LOSS = "phase_loss"
    COMMS_LOSS = "comms_loss"


@dataclass(frozen=True, slots=True)
class DeviceSimulationConfig:
    """Configuration for a single simulated device stream."""

    device_id: str
    motor_profile_id: str
    scenario: ScenarioName
    seed: int = 42
    firmware_version: str = "1.0.0"

    def __post_init__(self) -> None:
        if _DEVICE_ID_RE.fullmatch(self.device_id) is None:
            raise ValueError(
                f"Invalid device_id '{self.device_id}'; expected pattern {DEVICE_ID_PATTERN}"
            )
        if _PROFILE_ID_RE.fullmatch(self.motor_profile_id) is None:
            raise ValueError(
                f"Invalid motor_profile_id '{self.motor_profile_id}'; "
                f"expected pattern {MOTOR_PROFILE_ID_PATTERN}"
            )
        if _SEMVER_RE.fullmatch(self.firmware_version) is None:
            raise ValueError(
                f"Invalid firmware_version '{self.firmware_version}'; must be SemVer 2.0.0"
            )


@dataclass(frozen=True, slots=True)
class SimulatedTick:
    """Single simulation step output (telemetry payload + ground-truth label)."""

    tick_index: int
    timestamp: str
    device_id: str
    scenario: ScenarioName
    label: str
    publish: bool
    payload: dict[str, Any] | None


def derive_device_seed(base_seed: int, device_id: str) -> int:
    """Derive a cross-process deterministic 64-bit seed from base_seed and device_id."""
    digest = hashlib.sha256(f"{base_seed}:{device_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def format_utc_z(dt: datetime) -> str:
    """Format a UTC datetime into an ISO 8601 string ending in 'Z'."""
    utc_dt = dt.astimezone(UTC)
    if utc_dt.microsecond == 0:
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    frac = f"{utc_dt.microsecond:06d}".rstrip("0")
    return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"


def parse_start_time(raw: str | None) -> datetime:
    """Parse --start-time ISO UTC string or 'now'; defaults to DEFAULT_START_TIME."""
    if raw is None:
        return DEFAULT_START_TIME
    if raw.lower() == "now":
        return datetime.now(UTC).replace(microsecond=0)
    normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def validate_device_scenario(
    config: DeviceSimulationConfig,
    profile: MotorProfileSpec,
) -> None:
    """Validate compatibility between the scenario and motor profile."""
    if config.scenario == ScenarioName.PHASE_LOSS and profile.motor_type != "three_phase":
        raise ValueError(
            f"Scenario 'phase_loss' is only valid for three-phase motor profiles; "
            f"'{profile.id}' is '{profile.motor_type}'."
        )


def _ok_reading(key: MeasurementKey, value: float, decimals: int) -> dict[str, Any]:
    return {
        "value": round(float(value), decimals),
        "unit": MEASUREMENT_UNITS[key].value,
        "status": MeasurementStatus.OK.value,
    }


def _fault_reading(
    key: MeasurementKey,
    status: MeasurementStatus = MeasurementStatus.FAULT,
) -> dict[str, Any]:
    return {
        "value": None,
        "unit": MEASUREMENT_UNITS[key].value,
        "status": status.value,
    }


class MotorSimulator:
    """Deterministic telemetry and fault generator for one simulated motor device."""

    def __init__(
        self,
        config: DeviceSimulationConfig,
        profile: MotorProfileSpec,
        *,
        rate_hz: float = 1.0,
        duration_s: float = 600.0,
        start_time: datetime | None = None,
    ) -> None:
        if rate_hz <= 0.0:
            raise ValueError(f"rate_hz must be > 0, got {rate_hz}")
        if duration_s < 0.0:
            raise ValueError(f"duration_s must be >= 0, got {duration_s}")
        validate_device_scenario(config, profile)

        self.config = config
        self.profile = profile
        self.rate_hz = float(rate_hz)
        self.duration_s = float(duration_s)
        self.dt_s = 1.0 / self.rate_hz
        self.n_ticks = 0 if duration_s == 0.0 else max(1, round(duration_s * rate_hz))
        self.start_time = (start_time or DEFAULT_START_TIME).astimezone(UTC)

        self._rng = np.random.default_rng(config.seed)
        self._phase_offset = float(self._rng.uniform(0.0, 2.0 * math.pi))
        self._load_state = 0.85
        self._temp_c = 46.0 if profile.motor_type == "single_phase" else 50.0
        self._frozen_rpm = round(profile.rated_speed_rpm, 1)

    def _next_load_factor(self, tick_index: int, elapsed_s: float) -> float:
        scenario = self.config.scenario
        if scenario == ScenarioName.RPM_STUCK:
            # Deliberately swing load widely so current varies clearly while RPM stays frozen.
            return 0.85 + 0.28 * math.sin(
                2.0 * math.pi * (elapsed_s / 12.0 + 0.1) + self._phase_offset
            )

        target = 0.85 + 0.10 * math.sin(2.0 * math.pi * (elapsed_s / 45.0) + self._phase_offset)
        self._load_state = (
            0.80 * self._load_state + 0.20 * target + float(self._rng.normal(0.0, 0.015))
        )
        return float(np.clip(self._load_state, 0.55, 1.05))

    def _step(self, tick_index: int) -> SimulatedTick:
        elapsed_s = tick_index * self.dt_s
        progress = tick_index / max(self.n_ticks - 1, 1)
        ts_dt = self.start_time + timedelta(seconds=elapsed_s)
        ts_str = format_utc_z(ts_dt)

        scenario = self.config.scenario
        profile = self.profile

        # Always advance load and RNG consistently per tick
        load_factor = self._next_load_factor(tick_index, elapsed_s)
        freq_hz = profile.rated_frequency_hz + float(self._rng.normal(0.0, 0.018))
        sync_rpm = (120.0 * freq_hz) / float(profile.pole_count)
        rated_slip_rpm = max(5.0, profile.synchronous_rpm - profile.rated_speed_rpm)

        # Scenario-specific parameters
        publish = True
        label = ScenarioName.NORMAL.value
        wear_severity = 0.0
        unbalance_factor = 0.0
        voltage_scale = 1.0
        current_load_factor = load_factor
        temp_fault = False
        rpm_frozen = False
        phase_loss_active = False

        if scenario == ScenarioName.NORMAL:
            steady_temp = (45.0 if profile.motor_type == "single_phase" else 49.0) + 4.0 * (
                load_factor - 0.8
            )
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * steady_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.OVERHEATING:
            label = ScenarioName.OVERHEATING.value
            # Monotonic upward ramp reaching above critical_max regardless of short/long duration
            target_total_rise = 48.0
            step_base = target_total_rise / max(self.n_ticks - 1, 1)
            step_jitter = abs(float(self._rng.normal(0.0, step_base * 0.20)))
            if tick_index > 0:
                self._temp_c += max(0.01, step_base * 0.90 + step_jitter)

        elif scenario == ScenarioName.BEARING_WEAR:
            label = ScenarioName.BEARING_WEAR.value
            wear_severity = progress
            target_temp = 50.0 + 10.0 * wear_severity
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * target_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.OVERLOAD:
            label = ScenarioName.OVERLOAD.value
            # Current ramps smoothly from ~0.92x rated up to ~1.48x rated (above warn and critical)
            current_load_factor = 0.92 + 0.56 * progress
            target_temp = 50.0 + 22.0 * progress
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * target_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.SENSOR_DISCONNECT:
            disconnect_start = 1 if self.n_ticks >= 5 else 0
            if self.n_ticks >= 10:
                disconnect_start = max(1, int(0.2 * self.n_ticks))
            if tick_index >= disconnect_start:
                temp_fault = True
                label = ScenarioName.SENSOR_DISCONNECT.value
            steady_temp = 47.0 + 3.0 * (load_factor - 0.8)
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * steady_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.RPM_STUCK:
            label = ScenarioName.RPM_STUCK.value
            rpm_frozen = True
            steady_temp = 47.0 + 3.0 * (load_factor - 0.8)
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * steady_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.VOLTAGE_SAG:
            sag_start = 0 if self.n_ticks < 5 else max(1, int(0.15 * self.n_ticks))
            sag_end = (
                self.n_ticks if self.n_ticks < 5 else max(sag_start + 1, int(0.90 * self.n_ticks))
            )
            if sag_start <= tick_index < sag_end:
                label = ScenarioName.VOLTAGE_SAG.value
                voltage_scale = 0.78  # ~179V on 230V, ~312V on 400V (below critical_min)
                current_load_factor = min(1.25, load_factor * 1.18)
            steady_temp = 48.0 + 5.0 * (1.0 - voltage_scale)
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * steady_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.PHASE_LOSS:
            label = ScenarioName.PHASE_LOSS.value
            phase_loss_active = True
            unbalance_factor = 0.65
            target_temp = 54.0 + 16.0 * progress
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * target_temp + float(self._rng.normal(0.0, 0.08))
            )

        elif scenario == ScenarioName.COMMS_LOSS:
            outage_start = 1 if self.n_ticks < 6 else max(1, int(0.30 * self.n_ticks))
            outage_end = max(outage_start + 1, int(0.70 * self.n_ticks))
            if outage_start <= tick_index < outage_end:
                publish = False
                label = ScenarioName.COMMS_LOSS.value
            steady_temp = 47.0 + 3.0 * (load_factor - 0.8)
            self._temp_c = (
                0.92 * self._temp_c + 0.08 * steady_temp + float(self._rng.normal(0.0, 0.08))
            )

        # Compute physical RPM
        if rpm_frozen:
            rpm = self._frozen_rpm
            true_rpm = sync_rpm - rated_slip_rpm * current_load_factor
        else:
            rpm = (
                sync_rpm - rated_slip_rpm * current_load_factor + float(self._rng.normal(0.0, 1.8))
            )
            true_rpm = rpm

        # Compute vibration features via synthetic acceleration signal + shared ML formulas
        vib = simulate_vibration_features(
            self._rng,
            rpm=true_rpm,
            load_factor=current_load_factor,
            wear_severity=wear_severity,
            unbalance_factor=unbalance_factor,
        )

        # Assemble measurements matching contracts/telemetry.schema.json
        measurements: dict[str, dict[str, Any]] = {}
        if temp_fault:
            measurements[MeasurementKey.TEMPERATURE_C.value] = _fault_reading(
                MeasurementKey.TEMPERATURE_C, MeasurementStatus.FAULT
            )
        else:
            measurements[MeasurementKey.TEMPERATURE_C.value] = _ok_reading(
                MeasurementKey.TEMPERATURE_C, self._temp_c, 2
            )

        measurements[MeasurementKey.RPM.value] = _ok_reading(MeasurementKey.RPM, rpm, 1)
        measurements[MeasurementKey.FREQUENCY_HZ.value] = _ok_reading(
            MeasurementKey.FREQUENCY_HZ, freq_hz, 3
        )

        # Electrical measurements
        current_ratio = 0.28 + 0.72 * current_load_factor
        if profile.motor_type == "single_phase":
            voltage = profile.rated_voltage_v * voltage_scale + float(self._rng.normal(0.0, 1.1))
            current = max(
                0.05, profile.rated_current_a * current_ratio + float(self._rng.normal(0.0, 0.05))
            )
            measurements[MeasurementKey.VOLTAGE_V.value] = _ok_reading(
                MeasurementKey.VOLTAGE_V, voltage, 2
            )
            measurements[MeasurementKey.CURRENT_A.value] = _ok_reading(
                MeasurementKey.CURRENT_A, current, 3
            )
        else:
            v_nom = profile.rated_voltage_v * voltage_scale
            i_nom = profile.rated_current_a * current_ratio
            if phase_loss_active:
                v_l1 = v_nom + float(self._rng.normal(0.0, 1.5))
                v_l2 = v_nom + float(self._rng.normal(0.0, 1.5))
                v_l3 = abs(float(self._rng.normal(0.5, 0.4)))  # near zero lost phase L3
                i_l1 = profile.rated_current_a * 1.38 + float(self._rng.normal(0.0, 0.12))
                i_l2 = profile.rated_current_a * 1.38 + float(self._rng.normal(0.0, 0.12))
                i_l3 = abs(float(self._rng.normal(0.03, 0.02)))  # near zero current on L3
            else:
                v_l1 = v_nom + float(self._rng.normal(0.0, 1.4))
                v_l2 = v_nom + float(self._rng.normal(0.0, 1.4))
                v_l3 = v_nom + float(self._rng.normal(0.0, 1.4))
                i_l1 = max(0.05, i_nom + float(self._rng.normal(0.0, 0.09)))
                i_l2 = max(0.05, i_nom + float(self._rng.normal(0.0, 0.09)))
                i_l3 = max(0.05, i_nom + float(self._rng.normal(0.0, 0.09)))

            measurements[MeasurementKey.VOLTAGE_V_L1.value] = _ok_reading(
                MeasurementKey.VOLTAGE_V_L1, v_l1, 2
            )
            measurements[MeasurementKey.VOLTAGE_V_L2.value] = _ok_reading(
                MeasurementKey.VOLTAGE_V_L2, v_l2, 2
            )
            measurements[MeasurementKey.VOLTAGE_V_L3.value] = _ok_reading(
                MeasurementKey.VOLTAGE_V_L3, v_l3, 2
            )
            measurements[MeasurementKey.CURRENT_A_L1.value] = _ok_reading(
                MeasurementKey.CURRENT_A_L1, i_l1, 3
            )
            measurements[MeasurementKey.CURRENT_A_L2.value] = _ok_reading(
                MeasurementKey.CURRENT_A_L2, i_l2, 3
            )
            measurements[MeasurementKey.CURRENT_A_L3.value] = _ok_reading(
                MeasurementKey.CURRENT_A_L3, i_l3, 3
            )

        measurements[MeasurementKey.VIBRATION_RMS_G.value] = _ok_reading(
            MeasurementKey.VIBRATION_RMS_G, vib.rms_g, 4
        )
        measurements[MeasurementKey.VIBRATION_PEAK_G.value] = _ok_reading(
            MeasurementKey.VIBRATION_PEAK_G, vib.peak_g, 4
        )
        measurements[MeasurementKey.VIBRATION_CREST_FACTOR.value] = _ok_reading(
            MeasurementKey.VIBRATION_CREST_FACTOR, vib.crest_factor, 3
        )
        measurements[MeasurementKey.VIBRATION_KURTOSIS.value] = _ok_reading(
            MeasurementKey.VIBRATION_KURTOSIS, vib.kurtosis, 3
        )

        if not publish:
            return SimulatedTick(
                tick_index=tick_index,
                timestamp=ts_str,
                device_id=self.config.device_id,
                scenario=scenario,
                label=label,
                publish=False,
                payload=None,
            )

        alarm_state = evaluate_alarm_state(profile, measurements)
        if phase_loss_active:
            alarm_state = AlarmState.CRITICAL

        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "device_id": self.config.device_id,
            "motor_profile_id": self.config.motor_profile_id,
            "timestamp": ts_str,
            "state": MotorState.RUNNING.value,
            "firmware_version": self.config.firmware_version,
            "alarm_state": alarm_state.value,
            "measurements": measurements,
        }
        # Validate every generated payload against the canonical Pydantic v2 model
        TelemetryPayload.model_validate(payload)

        return SimulatedTick(
            tick_index=tick_index,
            timestamp=ts_str,
            device_id=self.config.device_id,
            scenario=scenario,
            label=label,
            publish=True,
            payload=payload,
        )

    def generate(self) -> Iterator[SimulatedTick]:
        """Yield SimulatedTick objects for the configured duration and rate."""
        for tick_idx in range(self.n_ticks):
            yield self._step(tick_idx)
