"""Pure top-level telemetry rules engine orchestrator (zero DB or MQTT side effects)."""

from __future__ import annotations

from collections import deque

from app.rules.config import RuleConfig
from app.rules.evaluators import (
    apply_debounce_and_hysteresis,
    evaluate_sensor_plausibility,
    evaluate_speed_deviation,
    evaluate_temperature_rise_rate,
    evaluate_three_phase_rules,
    evaluate_thresholds,
)
from app.rules.types import (
    EvaluationResult,
    MotorProfileData,
    RuleEvaluationState,
    RuleSignal,
)
from app.schemas.telemetry import TelemetryPayload


def evaluate_telemetry(
    payload: TelemetryPayload,
    profile: MotorProfileData,
    state: RuleEvaluationState | None = None,
    config: RuleConfig | None = None,
) -> EvaluationResult:
    """Evaluate all rules for one telemetry payload without mutating inputs or touching DB."""
    cfg = config or RuleConfig()
    curr_state = state.clone() if state is not None else RuleEvaluationState()

    sensor_signals, faulty_channels, next_last_valid, next_rpm_curr = (
        evaluate_sensor_plausibility(payload, profile, curr_state, cfg)
    )

    threshold_signals = evaluate_thresholds(payload, profile, faulty_channels, cfg)
    rise_signals, next_temp_history = evaluate_temperature_rise_rate(
        payload, list(curr_state.temp_history), faulty_channels, cfg
    )
    speed_signals = evaluate_speed_deviation(payload, profile, faulty_channels, cfg)
    three_phase_signals = evaluate_three_phase_rules(payload, profile, faulty_channels, cfg)

    all_signals: list[RuleSignal] = [
        *sensor_signals,
        *threshold_signals,
        *rise_signals,
        *speed_signals,
        *three_phase_signals,
    ]

    transitions, next_conditions, alarm_state = apply_debounce_and_hysteresis(
        all_signals,
        curr_state.conditions,
        payload.timestamp,
        cfg,
    )

    next_state = RuleEvaluationState(
        temp_history=deque(next_temp_history),
        last_valid=next_last_valid,
        rpm_current_history=deque(next_rpm_curr),
        conditions=next_conditions,
    )

    return EvaluationResult(
        alarm_state=alarm_state,
        transitions=transitions,
        faulty_channels=frozenset(faulty_channels),
        signals=all_signals,
        next_state=next_state,
    )
