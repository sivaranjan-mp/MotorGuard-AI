"""Pure rules engine package for MotorGuard AI."""

from app.rules.config import PhysicalRange, RuleConfig
from app.rules.engine import evaluate_telemetry
from app.rules.evaluators import (
    apply_debounce_and_hysteresis,
    compute_three_phase_imbalance_pct,
    evaluate_sensor_plausibility,
    evaluate_speed_deviation,
    evaluate_temperature_rise_rate,
    evaluate_three_phase_rules,
    evaluate_thresholds,
)
from app.rules.types import (
    ConditionTracker,
    EvaluationResult,
    EventCategory,
    EventSeverity,
    MotorProfileData,
    RuleEvaluationState,
    RuleSignal,
    RuleTransition,
    ThresholdLimits,
)

__all__ = [
    "ConditionTracker",
    "EvaluationResult",
    "EventCategory",
    "EventSeverity",
    "MotorProfileData",
    "PhysicalRange",
    "RuleConfig",
    "RuleEvaluationState",
    "RuleSignal",
    "RuleTransition",
    "ThresholdLimits",
    "apply_debounce_and_hysteresis",
    "compute_three_phase_imbalance_pct",
    "evaluate_sensor_plausibility",
    "evaluate_speed_deviation",
    "evaluate_telemetry",
    "evaluate_temperature_rise_rate",
    "evaluate_three_phase_rules",
    "evaluate_thresholds",
]