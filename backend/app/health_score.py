"""Pure motor health score calculation (decision-support indicator, not a diagnosis)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.rules.types import EventCategory, EventSeverity, MotorProfileData, ThresholdLimits

INDICATOR_NAMES: tuple[str, ...] = (
    "temperature",
    "current",
    "vibration",
    "rpm",
    "voltage",
    "frequency",
)

DEFAULT_INDICATOR_WEIGHTS: dict[str, float] = {
    "temperature": 0.22,
    "current": 0.20,
    "vibration": 0.22,
    "rpm": 0.12,
    "voltage": 0.14,
    "frequency": 0.10,
}


def validate_indicator_weights(weights: Mapping[str, float]) -> dict[str, float]:
    """Validate that weights cover all 6 indicators, are non-negative, and sum to 1.0."""
    missing = [name for name in INDICATOR_NAMES if name not in weights]
    if missing:
        raise ValueError(f"Missing health score weight(s) for: {', '.join(missing)}")

    extra = [name for name in weights if name not in INDICATOR_NAMES]
    if extra:
        raise ValueError(f"Unknown health score indicator weight(s): {', '.join(extra)}")

    cleaned: dict[str, float] = {}
    for name in INDICATOR_NAMES:
        raw = float(weights[name])
        if not math.isfinite(raw) or raw < 0.0 or raw > 1.0:
            raise ValueError(f"Weight for '{name}' must be finite and in [0.0, 1.0], got {raw}")
        cleaned[name] = raw

    total = sum(cleaned.values())
    if abs(total - 1.0) > 1e-6:
        raise ValueError(f"Health score indicator weights must sum to 1.0, got {total:.6f}")

    return cleaned


@dataclass(frozen=True, slots=True)
class HealthScoreConfig:
    """Validated configuration for the motor health decision-support indicator."""

    weights: Mapping[str, float] | None = None
    min_confidence: float = 0.5
    min_history_samples: int = 5
    baseline_temperature_c: float = 45.0
    baseline_vibration_rms_g: float = 0.18
    baseline_vibration_peak_g: float = 0.55
    open_warning_event_penalty: float = 5.0
    open_critical_event_penalty: float = 15.0
    max_event_penalty: float = 30.0
    max_duration_above_warn_penalty: float = 10.0
    max_trend_penalty: float = 10.0
    temp_trend_deadband_c_per_min: float = 0.5
    temp_trend_critical_c_per_min: float = 10.0
    vibration_trend_deadband_g_per_min: float = 0.02
    vibration_trend_critical_g_per_min: float = 0.25

    def __post_init__(self) -> None:
        raw_weights = (
            dict(DEFAULT_INDICATOR_WEIGHTS)
            if self.weights is None
            else dict(self.weights)
        )
        validated = validate_indicator_weights(raw_weights)
        object.__setattr__(self, "weights", validated)
        if not (0.0 <= self.min_confidence <= 1.0):
            raise ValueError("min_confidence must be in [0.0, 1.0]")
        if self.min_history_samples < 1:
            raise ValueError("min_history_samples must be >= 1")

    def resolved_weights(self) -> dict[str, float]:
        """Return validated indicator weight mapping."""
        assert self.weights is not None
        return dict(self.weights)


@dataclass(frozen=True, slots=True)
class TelemetrySample:
    """Pure telemetry snapshot used as input to health score calculation."""

    ts: datetime
    measurements: Mapping[str, Mapping[str, Any]]
    state: str = "running"


@dataclass(frozen=True, slots=True)
class OpenEventInput:
    """Pure open-event input used for health score penalties and diagnostics."""

    category: str
    severity: str
    code: str
    ts: datetime


@dataclass(frozen=True, slots=True)
class HealthScoreResult:
    """Structured decision-support health score output (not a diagnosis)."""

    score: float
    confidence: float
    min_confidence: float
    contributing_factors: list[str]
    missing_inputs: list[str]


def _extract_ok_value(
    measurements: Mapping[str, Mapping[str, Any]],
    key: str,
) -> tuple[float | None, bool]:
    """Return (numeric_value, is_faulted_or_missing) for one telemetry channel."""
    reading = measurements.get(key)
    if reading is None:
        return None, True
    status = reading.get("status")
    value = reading.get("value")
    if status != "ok" or value is None or isinstance(value, bool):
        return None, True
    if not isinstance(value, (int, float)):
        return None, True
    fval = float(value)
    if not math.isfinite(fval):
        return None, True
    return fval, False


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _normalize_against_bounds(
    value: float,
    baseline: float,
    limits: ThresholdLimits | None,
) -> float:
    """Normalize a value's deviation from baseline into [0, 1] (warn ~ 0.5, critical = 1.0)."""
    if limits is None:
        return 0.0

    # Ensure baseline rests inside warning bounds if two-sided limits exist.
    effective_baseline = baseline
    if limits.warn_min is not None and limits.warn_max is not None:
        if not (limits.warn_min <= effective_baseline <= limits.warn_max):
            effective_baseline = 0.5 * (limits.warn_min + limits.warn_max)
    elif limits.warn_max is not None and effective_baseline > limits.warn_max:
        effective_baseline = limits.warn_max * 0.65
    elif limits.warn_min is not None and effective_baseline < limits.warn_min:
        effective_baseline = limits.warn_min * 1.15

    if value >= effective_baseline:
        warn = limits.warn_max
        crit = limits.critical_max
        if warn is not None and crit is not None:
            if value <= warn:
                span = max(warn - effective_baseline, 1e-9)
                return _clamp01(0.5 * (value - effective_baseline) / span)
            span = max(crit - warn, 1e-9)
            return _clamp01(0.5 + 0.5 * (value - warn) / span)
        if warn is not None:
            span = max(warn - effective_baseline, 1e-9)
            return _clamp01(0.5 * (value - effective_baseline) / span)
        if crit is not None:
            span = max(crit - effective_baseline, 1e-9)
            return _clamp01((value - effective_baseline) / span)
        return 0.0

    warn = limits.warn_min
    crit = limits.critical_min
    if warn is not None and crit is not None:
        if value >= warn:
            span = max(effective_baseline - warn, 1e-9)
            return _clamp01(0.5 * (effective_baseline - value) / span)
        span = max(warn - crit, 1e-9)
        return _clamp01(0.5 + 0.5 * (warn - value) / span)
    if warn is not None:
        span = max(effective_baseline - warn, 1e-9)
        return _clamp01(0.5 * (effective_baseline - value) / span)
    if crit is not None:
        span = max(effective_baseline - crit, 1e-9)
        return _clamp01((effective_baseline - value) / span)
    return 0.0


def _temperature_baseline(profile: MotorProfileData, cfg: HealthScoreConfig) -> float:
    limits = profile.thresholds.get("temperature_c")
    if limits is not None and limits.warn_max is not None:
        return min(cfg.baseline_temperature_c, limits.warn_max * 0.65)
    return cfg.baseline_temperature_c


def _evaluate_sample_indicators(
    sample: TelemetrySample,
    profile: MotorProfileData,
    cfg: HealthScoreConfig,
) -> tuple[dict[str, float], list[str]]:
    """Evaluate normalized [0..1] deviations for present indicators and list missing ones."""
    m = sample.measurements
    deviations: dict[str, float] = {}
    missing: list[str] = []

    # 1. Temperature
    temp_val, _ = _extract_ok_value(m, "temperature_c")
    if temp_val is None:
        missing.append("temperature")
    else:
        deviations["temperature"] = _normalize_against_bounds(
            temp_val,
            _temperature_baseline(profile, cfg),
            profile.thresholds.get("temperature_c"),
        )

    # 2. Current
    if profile.motor_type == "three_phase":
        phase_keys = ("current_a_l1", "current_a_l2", "current_a_l3")
        phase_devs: list[float] = []
        phase_vals: list[float] = []
        for pkey in phase_keys:
            pval, _ = _extract_ok_value(m, pkey)
            if pval is not None:
                limits = profile.thresholds.get(pkey)
                baseline_i = profile.rated_current_a
                if limits is not None and limits.warn_max is not None:
                    baseline_i = min(profile.rated_current_a, limits.warn_max * 0.9)
                phase_devs.append(_normalize_against_bounds(pval, baseline_i, limits))
                phase_vals.append(pval)
        if len(phase_devs) < 3:
            missing.append("current")
        else:
            dev_i = max(phase_devs)
            avg_i = sum(phase_vals) / len(phase_vals)
            if avg_i > 0.1 * profile.rated_current_a:
                imbalance = max(abs(v - avg_i) for v in phase_vals) / avg_i
                # 20% imbalance -> 0.5, 40% imbalance -> 1.0
                imb_dev = _clamp01((imbalance - 0.05) / 0.35)
                dev_i = max(dev_i, imb_dev)
            deviations["current"] = dev_i
    else:
        curr_val, _ = _extract_ok_value(m, "current_a")
        if curr_val is None:
            missing.append("current")
        else:
            limits = profile.thresholds.get("current_a")
            baseline_i = profile.rated_current_a
            if limits is not None and limits.warn_max is not None:
                baseline_i = min(profile.rated_current_a, limits.warn_max * 0.9)
            deviations["current"] = _normalize_against_bounds(curr_val, baseline_i, limits)

    # 3. Vibration
    vib_rms, _ = _extract_ok_value(m, "vibration_rms_g")
    vib_peak, _ = _extract_ok_value(m, "vibration_peak_g")
    if vib_rms is None and vib_peak is None:
        missing.append("vibration")
    else:
        vib_devs: list[float] = []
        if vib_rms is not None:
            vib_devs.append(
                _normalize_against_bounds(
                    vib_rms,
                    cfg.baseline_vibration_rms_g,
                    profile.thresholds.get("vibration_rms_g"),
                )
            )
        if vib_peak is not None:
            vib_devs.append(
                _normalize_against_bounds(
                    vib_peak,
                    cfg.baseline_vibration_peak_g,
                    profile.thresholds.get("vibration_peak_g"),
                )
            )
        deviations["vibration"] = max(vib_devs)

    # 4. RPM
    rpm_val, _ = _extract_ok_value(m, "rpm")
    if rpm_val is None:
        missing.append("rpm")
    else:
        deviations["rpm"] = _normalize_against_bounds(
            rpm_val,
            profile.rated_speed_rpm,
            profile.thresholds.get("rpm"),
        )

    # 5. Voltage
    if profile.motor_type == "three_phase":
        v_keys = ("voltage_v_l1", "voltage_v_l2", "voltage_v_l3")
        v_devs: list[float] = []
        v_vals: list[float] = []
        for vkey in v_keys:
            vval, _ = _extract_ok_value(m, vkey)
            if vval is not None:
                v_devs.append(
                    _normalize_against_bounds(
                        vval,
                        profile.rated_voltage_v,
                        profile.thresholds.get(vkey),
                    )
                )
                v_vals.append(vval)
        if len(v_devs) < 3:
            missing.append("voltage")
        else:
            dev_v = max(v_devs)
            avg_v = sum(v_vals) / len(v_vals)
            if avg_v > 1.0:
                unbalance = max(abs(v - avg_v) for v in v_vals) / avg_v
                # 3% unbalance -> 0.5, 6% -> 1.0
                unb_dev = _clamp01(unbalance / 0.06)
                dev_v = max(dev_v, unb_dev)
            deviations["voltage"] = dev_v
    else:
        volt_val, _ = _extract_ok_value(m, "voltage_v")
        if volt_val is None:
            missing.append("voltage")
        else:
            deviations["voltage"] = _normalize_against_bounds(
                volt_val,
                profile.rated_voltage_v,
                profile.thresholds.get("voltage_v"),
            )

    # 6. Frequency
    freq_val, _ = _extract_ok_value(m, "frequency_hz")
    if freq_val is None:
        missing.append("frequency")
    else:
        deviations["frequency"] = _normalize_against_bounds(
            freq_val,
            profile.rated_frequency_hz,
            profile.thresholds.get("frequency_hz"),
        )

    return deviations, missing


def _linear_slope_per_minute(points: Sequence[tuple[datetime, float]]) -> float | None:
    """Compute OLS slope in units per minute across chronological (ts, val) pairs."""
    if len(points) < 3:
        return None
    t0 = points[0][0]
    xs = [(ts - t0).total_seconds() / 60.0 for ts, _ in points]
    elapsed_min = xs[-1] - xs[0]
    if elapsed_min <= 1e-6:
        return None
    ys = [val for _, val in points]
    n = float(len(xs))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom <= 1e-12:
        return None
    numer = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True))
    return numer / denom


def compute_motor_health_score(
    *,
    samples: Sequence[TelemetrySample],
    profile: MotorProfileData,
    open_events: Sequence[OpenEventInput] = (),
    config: HealthScoreConfig | None = None,
) -> HealthScoreResult:
    """Compute deterministic motor health decision-support score (0..100) and confidence (0..1)."""
    cfg = config or HealthScoreConfig()
    weights = cfg.resolved_weights()

    if not samples:
        return HealthScoreResult(
            score=100.0,
            confidence=0.0,
            min_confidence=cfg.min_confidence,
            contributing_factors=[],
            missing_inputs=[*INDICATOR_NAMES, "telemetry_history"],
        )

    ordered = sorted(samples, key=lambda s: s.ts)
    latest = ordered[-1]
    latest_devs, missing_inputs = _evaluate_sample_indicators(latest, profile, cfg)

    contributing_factors: list[str] = []

    # Weighted deviation over present indicators only so missing sensors do NOT lower score.
    present_weight_sum = sum(weights[name] for name in latest_devs)
    if present_weight_sum > 0.0:
        weighted_dev = (
            sum(weights[name] * latest_devs[name] for name in latest_devs)
            / present_weight_sum
        )
    else:
        weighted_dev = 0.0

    base_score = 100.0 * (1.0 - _clamp01(weighted_dev))

    for name in sorted(latest_devs, key=lambda k: latest_devs[k], reverse=True):
        dev = latest_devs[name]
        if dev <= 0.0:
            continue
        severity_hint = "critical" if dev >= 1.0 else "warning" if dev >= 0.5 else "elevated"
        contributing_factors.append(
            f"{name} deviation {dev:.2f} ({severity_hint})"
        )

    # Penalty 1: Open non-sensor-fault warning/critical events
    event_penalty_raw = 0.0
    warn_events = 0
    crit_events = 0
    for ev in open_events:
        if ev.category == EventCategory.SENSOR_FAULT.value:
            continue
        if ev.severity == EventSeverity.CRITICAL.value:
            event_penalty_raw += cfg.open_critical_event_penalty
            crit_events += 1
        elif ev.severity == EventSeverity.WARNING.value:
            event_penalty_raw += cfg.open_warning_event_penalty
            warn_events += 1
    event_penalty = min(cfg.max_event_penalty, event_penalty_raw)
    if event_penalty > 0.0:
        contributing_factors.append(
            f"open events ({crit_events} critical, {warn_events} warning): -{event_penalty:.1f}"
        )

    # Penalty 2: Duration above warn level across recent window
    duration_penalty = 0.0
    if len(ordered) >= 2:
        total_span = (ordered[-1].ts - ordered[0].ts).total_seconds()
        above_warn_seconds = 0.0
        above_warn_count = 0
        sample_devs_list = [
            _evaluate_sample_indicators(s, profile, cfg)[0] for s in ordered
        ]
        for idx, devs in enumerate(sample_devs_list):
            is_above_warn = any(d >= 0.5 for d in devs.values())
            if is_above_warn:
                above_warn_count += 1
            if total_span > 0.0 and idx < len(ordered) - 1 and is_above_warn:
                above_warn_seconds += (ordered[idx + 1].ts - ordered[idx].ts).total_seconds()

        warn_fraction = (
            above_warn_seconds / total_span
            if total_span > 0.0
            else above_warn_count / len(ordered)
        )
        duration_penalty = cfg.max_duration_above_warn_penalty * _clamp01(warn_fraction)
    else:
        if any(d >= 0.5 for d in latest_devs.values()):
            duration_penalty = cfg.max_duration_above_warn_penalty

    if duration_penalty > 0.0:
        contributing_factors.append(
            f"duration above warn threshold: -{duration_penalty:.1f}"
        )

    # Penalty 3: Adverse rising trend slope (temperature or vibration RMS)
    temp_series: list[tuple[datetime, float]] = []
    vib_series: list[tuple[datetime, float]] = []
    for sample in ordered:
        t_val, _ = _extract_ok_value(sample.measurements, "temperature_c")
        if t_val is not None:
            temp_series.append((sample.ts, t_val))
        v_val, _ = _extract_ok_value(sample.measurements, "vibration_rms_g")
        if v_val is not None:
            vib_series.append((sample.ts, v_val))

    trend_severity = 0.0
    temp_slope = _linear_slope_per_minute(temp_series)
    if temp_slope is not None and temp_slope > cfg.temp_trend_deadband_c_per_min:
        denom = max(cfg.temp_trend_critical_c_per_min - cfg.temp_trend_deadband_c_per_min, 1e-6)
        trend_severity = max(
            trend_severity,
            _clamp01((temp_slope - cfg.temp_trend_deadband_c_per_min) / denom),
        )

    vib_slope = _linear_slope_per_minute(vib_series)
    if vib_slope is not None and vib_slope > cfg.vibration_trend_deadband_g_per_min:
        denom = max(
            cfg.vibration_trend_critical_g_per_min - cfg.vibration_trend_deadband_g_per_min,
            1e-6,
        )
        trend_severity = max(
            trend_severity,
            _clamp01((vib_slope - cfg.vibration_trend_deadband_g_per_min) / denom),
        )

    trend_penalty = cfg.max_trend_penalty * trend_severity
    if trend_penalty > 0.0:
        contributing_factors.append(f"adverse rising trend: -{trend_penalty:.1f}")

    final_score = max(
        0.0,
        min(100.0, base_score - event_penalty - duration_penalty - trend_penalty),
    )

    # Confidence 0..1: reduced by missing/faulted sensors and short data history
    sensor_factor = _clamp01(present_weight_sum)
    history_factor = _clamp01(len(ordered) / float(cfg.min_history_samples))
    confidence = _clamp01(sensor_factor * history_factor)

    return HealthScoreResult(
        score=round(final_score, 2),
        confidence=round(confidence, 4),
        min_confidence=cfg.min_confidence,
        contributing_factors=contributing_factors,
        missing_inputs=sorted(missing_inputs),
    )
