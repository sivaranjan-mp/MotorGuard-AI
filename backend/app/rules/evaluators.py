"""Pure, separately unit-testable rule evaluators (zero database dependencies)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.rules.config import RuleConfig
from app.rules.types import (
    ConditionTracker,
    EventCategory,
    EventSeverity,
    MotorProfileData,
    RuleEvaluationState,
    RuleSignal,
    RuleTransition,
    ThresholdLimits,
    severity_rank,
)
from app.schemas.telemetry import (
    AlarmState,
    MeasurementKey,
    MeasurementStatus,
    MotorState,
    TelemetryPayload,
)

_VOLTAGE_3P_KEYS = (
    MeasurementKey.VOLTAGE_V_L1,
    MeasurementKey.VOLTAGE_V_L2,
    MeasurementKey.VOLTAGE_V_L3,
)
_CURRENT_3P_KEYS = (
    MeasurementKey.CURRENT_A_L1,
    MeasurementKey.CURRENT_A_L2,
    MeasurementKey.CURRENT_A_L3,
)


def _extract_ok_float(
    payload: TelemetryPayload,
    key: MeasurementKey,
    faulty_channels: set[str] | frozenset[str],
) -> float | None:
    if key.value in faulty_channels:
        return None
    reading = payload.measurements.get(key)
    if reading is None or reading.status != MeasurementStatus.OK or reading.value is None:
        return None
    return float(reading.value)


def _extract_current_for_stuck_check(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    faulty_channels: set[str],
) -> float | None:
    if profile.motor_type == "single_phase":
        return _extract_ok_float(payload, MeasurementKey.CURRENT_A, faulty_channels)
    vals = [
        _extract_ok_float(payload, key, faulty_channels)
        for key in _CURRENT_3P_KEYS
    ]
    if any(v is None for v in vals):
        return None
    non_null = [v for v in vals if v is not None]
    return sum(non_null) / len(non_null)


def evaluate_sensor_plausibility(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    state: RuleEvaluationState,
    config: RuleConfig,
) -> tuple[
    list[RuleSignal],
    set[str],
    dict[str, tuple[datetime, float]],
    list[tuple[float, float]],
]:
    """Evaluate Rule 3: sensor status, physical range, implausible jumps, and stuck RPM."""
    signals: list[RuleSignal] = []
    faulty_channels: set[str] = set()
    next_last_valid = dict(state.last_valid)

    for key, reading in payload.measurements.items():
        key_str = key.value
        key_upper = key_str.upper()

        # 3a. Reported sensor status != ok
        if reading.status != MeasurementStatus.OK or reading.value is None:
            faulty_channels.add(key_str)
            signals.append(
                RuleSignal(
                    code=f"SENSOR_FAULT_{key_upper}",
                    category=EventCategory.SENSOR_FAULT,
                    trigger_severity=EventSeverity.WARNING,
                    clear_met=False,
                    message=f"Sensor '{key_str}' reported status '{reading.status.value}'",
                    details={"channel": key_str, "status": reading.status.value},
                    channel=key_str,
                )
            )
            continue

        signals.append(
            RuleSignal(
                code=f"SENSOR_FAULT_{key_upper}",
                category=EventCategory.SENSOR_FAULT,
                trigger_severity=None,
                clear_met=True,
                message=f"Sensor '{key_str}' status returned to ok",
                details={"channel": key_str, "status": reading.status.value},
                channel=key_str,
            )
        )

        val = float(reading.value)

        # 3b. Physical range check
        phys = config.physical_ranges.get(key_str)
        range_code = f"SENSOR_OUT_OF_RANGE_{key_upper}"
        if phys is not None:
            if val < phys.min_val or val > phys.max_val:
                faulty_channels.add(key_str)
                signals.append(
                    RuleSignal(
                        code=range_code,
                        category=EventCategory.SENSOR_FAULT,
                        trigger_severity=EventSeverity.WARNING,
                        clear_met=False,
                        message=(
                            f"Sensor '{key_str}' value {val} outside physical bounds "
                            f"[{phys.min_val}, {phys.max_val}]"
                        ),
                        details={
                            "channel": key_str,
                            "value": val,
                            "min_physical": phys.min_val,
                            "max_physical": phys.max_val,
                        },
                        channel=key_str,
                    )
                )
                continue

            clear_ok = (
                (phys.min_val + phys.hysteresis_margin)
                <= val
                <= (phys.max_val - phys.hysteresis_margin)
            )
            prev_tracker = state.conditions.get(range_code)
            if prev_tracker is not None and prev_tracker.is_open and not clear_ok:
                faulty_channels.add(key_str)
            signals.append(
                RuleSignal(
                    code=range_code,
                    category=EventCategory.SENSOR_FAULT,
                    trigger_severity=None,
                    clear_met=clear_ok,
                    message=f"Sensor '{key_str}' returned within physical bounds",
                    details={"channel": key_str, "value": val},
                    channel=key_str,
                )
            )

        # 3c. Implausible jump check
        jump_code = f"SENSOR_JUMP_{key_upper}"
        max_rate = config.max_jump_per_sec.get(key_str)
        prev_sample = next_last_valid.get(key_str)
        if max_rate is not None and prev_sample is not None:
            prev_ts, prev_val = prev_sample
            dt_s = (payload.timestamp - prev_ts).total_seconds()
            if 0.0 <= dt_s <= config.jump_max_dt_seconds:
                rate = abs(val - prev_val) / max(dt_s, 1.0)
                if rate > max_rate:
                    faulty_channels.add(key_str)
                    signals.append(
                        RuleSignal(
                            code=jump_code,
                            category=EventCategory.SENSOR_FAULT,
                            trigger_severity=EventSeverity.WARNING,
                            clear_met=False,
                            message=(
                                f"Sensor '{key_str}' jumped implausibly from {prev_val} to {val} "
                                f"in {dt_s:.2f}s"
                            ),
                            details={
                                "channel": key_str,
                                "previous_value": prev_val,
                                "value": val,
                                "dt_seconds": round(dt_s, 3),
                                "rate_per_sec": round(rate, 3),
                                "max_rate_per_sec": max_rate,
                            },
                            channel=key_str,
                        )
                    )
                    continue

            if dt_s >= 0.0:
                next_last_valid[key_str] = (payload.timestamp, val)
                signals.append(
                    RuleSignal(
                        code=jump_code,
                        category=EventCategory.SENSOR_FAULT,
                        trigger_severity=None,
                        clear_met=True,
                        message=f"Sensor '{key_str}' jump fault cleared",
                        details={"channel": key_str, "value": val},
                        channel=key_str,
                    )
                )
        elif prev_sample is None or payload.timestamp >= prev_sample[0]:
            next_last_valid[key_str] = (payload.timestamp, val)

    # 3d. Stuck RPM while current varies
    next_rpm_curr = list(state.rpm_current_history)
    rpm_val = _extract_ok_float(payload, MeasurementKey.RPM, faulty_channels)
    curr_val = _extract_current_for_stuck_check(payload, profile, faulty_channels)
    stuck_code = "SENSOR_STUCK_RPM"

    if rpm_val is not None and curr_val is not None and payload.state == MotorState.RUNNING:
        next_rpm_curr.append((rpm_val, curr_val))
        if len(next_rpm_curr) > config.stuck_window_samples:
            next_rpm_curr = next_rpm_curr[-config.stuck_window_samples :]

        if len(next_rpm_curr) >= config.stuck_min_samples:
            rpm_vals = [r for r, _ in next_rpm_curr]
            curr_vals = [c for _, c in next_rpm_curr]
            rpm_span = max(rpm_vals) - min(rpm_vals)
            curr_span = max(curr_vals) - min(curr_vals)
            min_curr_delta = max(
                config.stuck_current_delta_min_a,
                config.stuck_current_delta_ratio * profile.rated_current_a,
            )

            if rpm_span <= config.stuck_rpm_epsilon and curr_span >= min_curr_delta:
                faulty_channels.add("rpm")
                signals.append(
                    RuleSignal(
                        code=stuck_code,
                        category=EventCategory.SENSOR_FAULT,
                        trigger_severity=EventSeverity.WARNING,
                        clear_met=False,
                        message=(
                            f"RPM sensor appears stuck at {rpm_val} rpm across "
                            f"{len(next_rpm_curr)} samples while current varied by "
                            f"{curr_span:.3f} A"
                        ),
                        details={
                            "channel": "rpm",
                            "rpm_value": rpm_val,
                            "rpm_span": round(rpm_span, 4),
                            "current_span_a": round(curr_span, 4),
                            "samples": len(next_rpm_curr),
                        },
                        channel="rpm",
                    )
                )
            elif rpm_span > config.stuck_rpm_clear_delta:
                signals.append(
                    RuleSignal(
                        code=stuck_code,
                        category=EventCategory.SENSOR_FAULT,
                        trigger_severity=None,
                        clear_met=True,
                        message="RPM sensor readings resumed normal variation",
                        details={"channel": "rpm", "rpm_span": round(rpm_span, 4)},
                        channel="rpm",
                    )
                )
            else:
                prev_stuck = state.conditions.get(stuck_code)
                if prev_stuck is not None and prev_stuck.is_open:
                    faulty_channels.add("rpm")
                signals.append(
                    RuleSignal(
                        code=stuck_code,
                        category=EventCategory.SENSOR_FAULT,
                        trigger_severity=None,
                        clear_met=False,
                        message="RPM sensor remains in stuck hysteresis band",
                        details={"channel": "rpm", "rpm_span": round(rpm_span, 4)},
                        channel="rpm",
                    )
                )

    return signals, faulty_channels, next_last_valid, next_rpm_curr


def _threshold_clear_bounds(
    limits: ThresholdLimits,
    config: RuleConfig,
) -> tuple[float | None, float | None]:
    clear_min: float | None = limits.clear_min
    if clear_min is None and limits.warn_min is not None:
        margin = (
            limits.hysteresis
            if limits.hysteresis is not None
            else abs(limits.warn_min) * config.threshold_hysteresis_fraction
        )
        clear_min = limits.warn_min + margin

    clear_max: float | None = limits.clear_max
    if clear_max is None and limits.warn_max is not None:
        margin = (
            limits.hysteresis
            if limits.hysteresis is not None
            else abs(limits.warn_max) * config.threshold_hysteresis_fraction
        )
        clear_max = limits.warn_max - margin

    return clear_min, clear_max


def evaluate_thresholds(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    faulty_channels: set[str] | frozenset[str],
    config: RuleConfig,
) -> list[RuleSignal]:
    """Evaluate Rule 1: compare each non-faulty measurement against profile limits."""
    signals: list[RuleSignal] = []

    for key, reading in payload.measurements.items():
        key_str = key.value
        if key_str in faulty_channels:
            continue
        if reading.status != MeasurementStatus.OK or reading.value is None:
            continue
        limits = profile.thresholds.get(key_str)
        if limits is None:
            continue

        val = float(reading.value)
        code = f"THRESHOLD_{key_str.upper()}"
        trigger_sev: EventSeverity | None = None
        direction: str | None = None
        breached_limit: float | None = None

        if limits.critical_min is not None and val <= limits.critical_min:
            trigger_sev = EventSeverity.CRITICAL
            direction = "low"
            breached_limit = limits.critical_min
        elif limits.critical_max is not None and val >= limits.critical_max:
            trigger_sev = EventSeverity.CRITICAL
            direction = "high"
            breached_limit = limits.critical_max
        elif limits.warn_min is not None and val <= limits.warn_min:
            trigger_sev = EventSeverity.WARNING
            direction = "low"
            breached_limit = limits.warn_min
        elif limits.warn_max is not None and val >= limits.warn_max:
            trigger_sev = EventSeverity.WARNING
            direction = "high"
            breached_limit = limits.warn_max

        clear_min, clear_max = _threshold_clear_bounds(limits, config)
        clear_met = (clear_min is None or val > clear_min) and (
            clear_max is None or val < clear_max
        )

        if trigger_sev is not None:
            msg = (
                f"Measurement '{key_str}' ({val} {limits.unit}) breached {trigger_sev.value} "
                f"{direction} limit ({breached_limit} {limits.unit})"
            ).strip()
        else:
            msg = f"Measurement '{key_str}' ({val} {limits.unit}) within normal bounds".strip()

        signals.append(
            RuleSignal(
                code=code,
                category=EventCategory.MOTOR_FAULT,
                trigger_severity=trigger_sev,
                clear_met=clear_met,
                message=msg,
                details={
                    "channel": key_str,
                    "value": val,
                    "unit": limits.unit,
                    "direction": direction,
                    "limit": breached_limit,
                    "clear_min": clear_min,
                    "clear_max": clear_max,
                },
                channel=key_str,
            )
        )

    return signals


def _linear_slope_c_per_min(samples: list[tuple[datetime, float]]) -> float:
    """Compute ordinary least-squares slope in deg C per minute over timestamped samples."""
    t0 = samples[0][0]
    xs = [(ts - t0).total_seconds() / 60.0 for ts, _ in samples]
    ys = [val for _, val in samples]
    x_mean = sum(xs) / len(xs)
    y_mean = sum(ys) / len(ys)
    denom = sum((x - x_mean) ** 2 for x in xs)
    if denom <= 0.0:
        return 0.0
    numer = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys, strict=True))
    return numer / denom


def evaluate_temperature_rise_rate(
    payload: TelemetryPayload,
    temp_history: list[tuple[datetime, float]],
    faulty_channels: set[str] | frozenset[str],
    config: RuleConfig,
) -> tuple[list[RuleSignal], list[tuple[datetime, float]]]:
    """Evaluate Rule 2: temperature rise rate (deg C per minute) over a configurable window."""
    temp_val = _extract_ok_float(payload, MeasurementKey.TEMPERATURE_C, faulty_channels)
    if temp_val is None:
        return [], list(temp_history)

    updated = list(temp_history)
    if not updated or payload.timestamp > updated[-1][0]:
        updated.append((payload.timestamp, temp_val))
    elif payload.timestamp < updated[-1][0]:
        # Out-of-order sample: ignore without corrupting monotonic window
        return [], updated

    cutoff = payload.timestamp - timedelta(seconds=config.temp_rise_window_seconds)
    updated = [(ts, v) for ts, v in updated if ts >= cutoff]

    if len(updated) < config.temp_rise_min_samples:
        return [], updated

    dt_span_s = (updated[-1][0] - updated[0][0]).total_seconds()
    if dt_span_s < config.temp_rise_min_elapsed_seconds:
        return [], updated

    rate_c_per_min = _linear_slope_c_per_min(updated)
    trigger_sev: EventSeverity | None = None
    if rate_c_per_min >= config.temp_rise_critical_c_per_min:
        trigger_sev = EventSeverity.CRITICAL
    elif rate_c_per_min >= config.temp_rise_warn_c_per_min:
        trigger_sev = EventSeverity.WARNING

    clear_met = rate_c_per_min <= config.temp_rise_clear_c_per_min
    return (
        [
            RuleSignal(
                code="TEMP_RISE_RATE_HIGH",
                category=EventCategory.MOTOR_FAULT,
                trigger_severity=trigger_sev,
                clear_met=clear_met,
                message=(
                    f"Temperature rise rate {rate_c_per_min:.2f} C/min over "
                    f"{dt_span_s:.1f}s window"
                ),
                details={
                    "rate_c_per_min": round(rate_c_per_min, 3),
                    "window_seconds": config.temp_rise_window_seconds,
                    "elapsed_seconds": round(dt_span_s, 2),
                    "samples": len(updated),
                    "warn_c_per_min": config.temp_rise_warn_c_per_min,
                    "critical_c_per_min": config.temp_rise_critical_c_per_min,
                    "clear_c_per_min": config.temp_rise_clear_c_per_min,
                },
                channel="temperature_c",
            )
        ],
        updated,
    )


def evaluate_speed_deviation(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    faulty_channels: set[str] | frozenset[str],
    config: RuleConfig,
) -> list[RuleSignal]:
    """Evaluate Rule 4: shaft speed deviation versus expected RPM for reported motor state."""
    rpm_val = _extract_ok_float(payload, MeasurementKey.RPM, faulty_channels)
    if rpm_val is None or payload.state == MotorState.UNKNOWN:
        return []

    code = "SPEED_DEVIATION"
    trigger_sev: EventSeverity | None = None
    clear_met = True
    expected_rpm: float
    deviation_pct: float

    if payload.state == MotorState.STOPPED:
        expected_rpm = 0.0
        deviation_pct = 0.0
        if rpm_val >= config.speed_stopped_warn_rpm:
            trigger_sev = EventSeverity.WARNING
        clear_met = rpm_val <= config.speed_stopped_clear_rpm
        msg = f"Motor state is 'stopped' but measured speed is {rpm_val:.1f} rpm"
    elif payload.state == MotorState.RUNNING:
        expected_rpm = profile.rated_speed_rpm
        if expected_rpm <= 0.0:
            return []
        deviation_pct = abs(rpm_val - expected_rpm) / expected_rpm * 100.0
        if deviation_pct >= config.speed_dev_critical_pct:
            trigger_sev = EventSeverity.CRITICAL
        elif deviation_pct >= config.speed_dev_warn_pct:
            trigger_sev = EventSeverity.WARNING
        clear_met = deviation_pct <= config.speed_dev_clear_pct
        msg = (
            f"Speed deviation {deviation_pct:.1f}% ({rpm_val:.1f} rpm vs "
            f"rated {expected_rpm:.1f} rpm)"
        )
    else:
        # starting or tripped: only flag overspeed above rated
        expected_rpm = profile.rated_speed_rpm
        if expected_rpm <= 0.0:
            return []
        deviation_pct = max(0.0, (rpm_val - expected_rpm) / expected_rpm * 100.0)
        if deviation_pct >= config.speed_dev_critical_pct:
            trigger_sev = EventSeverity.CRITICAL
        clear_met = deviation_pct <= config.speed_dev_clear_pct
        msg = f"Overspeed during '{payload.state.value}' state: {rpm_val:.1f} rpm"

    return [
        RuleSignal(
            code=code,
            category=EventCategory.MOTOR_FAULT,
            trigger_severity=trigger_sev,
            clear_met=clear_met,
            message=msg,
            details={
                "state": payload.state.value,
                "rpm": rpm_val,
                "expected_rpm": expected_rpm,
                "deviation_pct": round(deviation_pct, 2),
            },
            channel="rpm",
        )
    ]


def compute_three_phase_imbalance_pct(v1: float, v2: float, v3: float) -> tuple[float, float]:
    """Return (mean, max_deviation_pct) for three-phase quantities per NEMA MG-1."""
    mean_val = (v1 + v2 + v3) / 3.0
    if mean_val <= 0.0:
        return 0.0, 0.0
    max_dev = max(abs(v1 - mean_val), abs(v2 - mean_val), abs(v3 - mean_val))
    return mean_val, (max_dev / mean_val) * 100.0


def evaluate_three_phase_rules(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    faulty_channels: set[str] | frozenset[str],
    config: RuleConfig,
) -> list[RuleSignal]:
    """Evaluate Rule 5: three-phase voltage/current imbalance and phase loss indication."""
    if profile.motor_type != "three_phase":
        return []

    signals: list[RuleSignal] = []

    v_vals = [_extract_ok_float(payload, k, faulty_channels) for k in _VOLTAGE_3P_KEYS]
    voltages: tuple[float, float, float] | None = None
    if all(v is not None for v in v_vals):
        v1, v2, v3 = (float(v) for v in v_vals if v is not None)
        voltages = (v1, v2, v3)
        mean_v, v_imb_pct = compute_three_phase_imbalance_pct(v1, v2, v3)
        if mean_v >= config.min_voltage_for_imbalance_v:
            v_sev: EventSeverity | None = None
            if v_imb_pct >= config.voltage_imbalance_critical_pct:
                v_sev = EventSeverity.CRITICAL
            elif v_imb_pct >= config.voltage_imbalance_warn_pct:
                v_sev = EventSeverity.WARNING
            signals.append(
                RuleSignal(
                    code="VOLTAGE_IMBALANCE",
                    category=EventCategory.MOTOR_FAULT,
                    trigger_severity=v_sev,
                    clear_met=v_imb_pct <= config.voltage_imbalance_clear_pct,
                    message=f"Three-phase voltage imbalance {v_imb_pct:.2f}%",
                    details={
                        "imbalance_pct": round(v_imb_pct, 2),
                        "mean_v": round(mean_v, 2),
                        "l1_v": v1,
                        "l2_v": v2,
                        "l3_v": v3,
                    },
                )
            )

    i_vals = [_extract_ok_float(payload, k, faulty_channels) for k in _CURRENT_3P_KEYS]
    currents: tuple[float, float, float] | None = None
    if all(i is not None for i in i_vals):
        i1, i2, i3 = (float(i) for i in i_vals if i is not None)
        currents = (i1, i2, i3)
        mean_i, i_imb_pct = compute_three_phase_imbalance_pct(i1, i2, i3)
        min_i_threshold = max(
            config.min_current_for_imbalance_a,
            config.min_current_for_imbalance_ratio * profile.rated_current_a,
        )
        if mean_i >= min_i_threshold:
            i_sev: EventSeverity | None = None
            if i_imb_pct >= config.current_imbalance_critical_pct:
                i_sev = EventSeverity.CRITICAL
            elif i_imb_pct >= config.current_imbalance_warn_pct:
                i_sev = EventSeverity.WARNING
            signals.append(
                RuleSignal(
                    code="CURRENT_IMBALANCE",
                    category=EventCategory.MOTOR_FAULT,
                    trigger_severity=i_sev,
                    clear_met=i_imb_pct <= config.current_imbalance_clear_pct,
                    message=f"Three-phase current imbalance {i_imb_pct:.2f}%",
                    details={
                        "imbalance_pct": round(i_imb_pct, 2),
                        "mean_a": round(mean_i, 3),
                        "l1_a": i1,
                        "l2_a": i2,
                        "l3_a": i3,
                    },
                )
            )

    # Phase loss indication
    voltage_loss = False
    voltage_healthy = True
    if voltages is not None:
        max_v, min_v = max(voltages), min(voltages)
        voltage_loss = (
            max_v >= config.phase_loss_active_voltage_ratio * profile.rated_voltage_v
            and min_v <= config.phase_loss_lost_voltage_ratio * profile.rated_voltage_v
        )
        voltage_healthy = min_v >= config.phase_loss_clear_voltage_ratio * profile.rated_voltage_v

    current_loss = False
    current_healthy = True
    if currents is not None and payload.state == MotorState.RUNNING:
        max_i, min_i = max(currents), min(currents)
        current_loss = (
            max_i >= config.phase_loss_active_current_ratio * profile.rated_current_a
            and min_i <= config.phase_loss_lost_current_ratio * profile.rated_current_a
        )
        current_healthy = min_i >= config.phase_loss_clear_current_ratio * profile.rated_current_a

    if voltages is not None or (currents is not None and payload.state == MotorState.RUNNING):
        phase_loss_triggered = voltage_loss or current_loss
        phase_loss_cleared = (not phase_loss_triggered) and (
            (payload.state == MotorState.STOPPED)
            or (voltage_healthy and current_healthy)
        )
        phase_details: dict[str, Any] = {}
        if voltages is not None:
            phase_details["voltages_v"] = list(voltages)
        if currents is not None:
            phase_details["currents_a"] = list(currents)
        signals.append(
            RuleSignal(
                code="PHASE_LOSS",
                category=EventCategory.MOTOR_FAULT,
                trigger_severity=EventSeverity.CRITICAL if phase_loss_triggered else None,
                clear_met=phase_loss_cleared,
                message="Three-phase loss detected (missing voltage or current on one phase)",
                details=phase_details,
            )
        )

    return signals


def apply_debounce_and_hysteresis(
    signals: list[RuleSignal],
    prev_conditions: dict[str, ConditionTracker],
    ts: datetime,
    config: RuleConfig,
) -> tuple[list[RuleTransition], dict[str, ConditionTracker], AlarmState]:
    """Apply Rule 6 debounce/hysteresis and prevent duplicate open events."""
    transitions: list[RuleTransition] = []
    next_conditions: dict[str, ConditionTracker] = {}
    seen_codes: set[str] = set()

    debounce_n = max(1, config.debounce_samples)
    clear_n = max(1, config.clear_debounce_samples)

    for sig in signals:
        seen_codes.add(sig.code)
        prev = prev_conditions.get(sig.code, ConditionTracker())

        if sig.trigger_severity is not None:
            new_triggers = prev.consecutive_triggers + 1
            new_critical = (
                prev.consecutive_critical + 1
                if sig.trigger_severity == EventSeverity.CRITICAL
                else 0
            )
            if not prev.is_open:
                if new_triggers >= debounce_n:
                    open_sev = (
                        EventSeverity.CRITICAL
                        if new_critical >= debounce_n
                        else EventSeverity.WARNING
                        if sig.trigger_severity in (EventSeverity.WARNING, EventSeverity.CRITICAL)
                        else sig.trigger_severity
                    )
                    next_conditions[sig.code] = ConditionTracker(
                        consecutive_triggers=new_triggers,
                        consecutive_critical=new_critical,
                        consecutive_clears=0,
                        is_open=True,
                        open_severity=open_sev,
                        open_category=sig.category,
                    )
                    transitions.append(
                        RuleTransition(
                            action="open",
                            code=sig.code,
                            category=sig.category,
                            severity=open_sev,
                            message=sig.message,
                            details=dict(sig.details),
                            ts=ts,
                        )
                    )
                else:
                    next_conditions[sig.code] = ConditionTracker(
                        consecutive_triggers=new_triggers,
                        consecutive_critical=new_critical,
                        consecutive_clears=0,
                        is_open=False,
                    )
            else:
                current_sev = prev.open_severity or EventSeverity.WARNING
                should_escalate = (
                    sig.trigger_severity == EventSeverity.CRITICAL
                    and new_critical >= debounce_n
                    and severity_rank(EventSeverity.CRITICAL) > severity_rank(current_sev)
                )
                updated_sev = EventSeverity.CRITICAL if should_escalate else current_sev
                next_conditions[sig.code] = ConditionTracker(
                    consecutive_triggers=new_triggers,
                    consecutive_critical=new_critical,
                    consecutive_clears=0,
                    is_open=True,
                    open_severity=updated_sev,
                    open_category=prev.open_category or sig.category,
                )
                if should_escalate:
                    transitions.append(
                        RuleTransition(
                            action="escalate",
                            code=sig.code,
                            category=sig.category,
                            severity=EventSeverity.CRITICAL,
                            message=sig.message,
                            details=dict(sig.details),
                            ts=ts,
                        )
                    )
        elif prev.is_open:
            if sig.clear_met:
                new_clears = prev.consecutive_clears + 1
                if new_clears >= clear_n:
                    next_conditions[sig.code] = ConditionTracker(is_open=False)
                    transitions.append(
                        RuleTransition(
                            action="clear",
                            code=sig.code,
                            category=prev.open_category or sig.category,
                            severity=prev.open_severity or EventSeverity.WARNING,
                            message=sig.message,
                            details=dict(sig.details),
                            ts=ts,
                        )
                    )
                else:
                    next_conditions[sig.code] = ConditionTracker(
                        consecutive_triggers=0,
                        consecutive_critical=0,
                        consecutive_clears=new_clears,
                        is_open=True,
                        open_severity=prev.open_severity,
                        open_category=prev.open_category or sig.category,
                    )
            else:
                # Hysteresis hold band: stay open, reset clear debounce
                next_conditions[sig.code] = ConditionTracker(
                    consecutive_triggers=0,
                    consecutive_critical=0,
                    consecutive_clears=0,
                    is_open=True,
                    open_severity=prev.open_severity,
                    open_category=prev.open_category or sig.category,
                )
        else:
            next_conditions[sig.code] = ConditionTracker(is_open=False)

    # Preserve any previously tracked open conditions that did not receive a signal on this sample
    for code, prev in prev_conditions.items():
        if code in seen_codes:
            continue
        if prev.is_open:
            next_conditions[code] = ConditionTracker(
                consecutive_triggers=0,
                consecutive_critical=0,
                consecutive_clears=0,
                is_open=True,
                open_severity=prev.open_severity,
                open_category=prev.open_category,
            )

    alarm_state = AlarmState.NORMAL
    for tracker in next_conditions.values():
        if not tracker.is_open or tracker.open_severity is None:
            continue
        if tracker.open_severity == EventSeverity.CRITICAL:
            alarm_state = AlarmState.CRITICAL
            break
        if tracker.open_severity == EventSeverity.WARNING:
            alarm_state = AlarmState.WARNING

    return transitions, next_conditions, alarm_state
