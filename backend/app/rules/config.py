"""Pure, side-effect-free rules engine configuration and physical bounds."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class PhysicalRange:
    """Physically plausible measurement bounds and clear hysteresis margin."""

    min_val: float
    max_val: float
    hysteresis_margin: float = 0.0


def default_physical_ranges() -> dict[str, PhysicalRange]:
    """Return physical plausibility bounds for all supported telemetry channels."""
    return {
        "temperature_c": PhysicalRange(-40.0, 250.0, 2.0),
        "rpm": PhysicalRange(0.0, 20000.0, 5.0),
        "frequency_hz": PhysicalRange(0.0, 400.0, 0.5),
        "voltage_v": PhysicalRange(0.0, 1000.0, 2.0),
        "current_a": PhysicalRange(0.0, 500.0, 0.2),
        "voltage_v_l1": PhysicalRange(0.0, 1000.0, 2.0),
        "voltage_v_l2": PhysicalRange(0.0, 1000.0, 2.0),
        "voltage_v_l3": PhysicalRange(0.0, 1000.0, 2.0),
        "current_a_l1": PhysicalRange(0.0, 500.0, 0.2),
        "current_a_l2": PhysicalRange(0.0, 500.0, 0.2),
        "current_a_l3": PhysicalRange(0.0, 500.0, 0.2),
        "vibration_rms_g": PhysicalRange(0.0, 50.0, 0.05),
        "vibration_peak_g": PhysicalRange(0.0, 200.0, 0.1),
        "vibration_crest_factor": PhysicalRange(0.0, 50.0, 0.1),
        "vibration_kurtosis": PhysicalRange(0.0, 100.0, 0.1),
    }


def default_max_jump_per_sec() -> dict[str, float]:
    """Return maximum physically plausible rate of change per second per channel."""
    return {
        "temperature_c": 25.0,
        "rpm": 2000.0,
        "frequency_hz": 15.0,
        "voltage_v": 500.0,
        "current_a": 150.0,
        "voltage_v_l1": 500.0,
        "voltage_v_l2": 500.0,
        "voltage_v_l3": 500.0,
        "current_a_l1": 150.0,
        "current_a_l2": 150.0,
        "current_a_l3": 150.0,
    }


@dataclass(frozen=True, slots=True)
class RuleConfig:
    """Configurable thresholds, debounce, and hysteresis settings for all rules."""

    # Debounce & hysteresis
    debounce_samples: int = 3
    clear_debounce_samples: int = 1
    threshold_hysteresis_fraction: float = 0.02

    # Temperature rise rate (deg C / min)
    temp_rise_window_seconds: float = 60.0
    temp_rise_min_samples: int = 3
    temp_rise_min_elapsed_seconds: float = 10.0
    temp_rise_warn_c_per_min: float = 4.0
    temp_rise_critical_c_per_min: float = 10.0
    temp_rise_clear_c_per_min: float = 2.0

    # Sensor plausibility: physical bounds, jumps, stuck detection
    physical_ranges: dict[str, PhysicalRange] = field(default_factory=default_physical_ranges)
    max_jump_per_sec: dict[str, float] = field(default_factory=default_max_jump_per_sec)
    jump_max_dt_seconds: float = 10.0
    stuck_min_samples: int = 5
    stuck_window_samples: int = 10
    stuck_rpm_epsilon: float = 0.01
    stuck_rpm_clear_delta: float = 0.5
    stuck_current_delta_min_a: float = 0.15
    stuck_current_delta_ratio: float = 0.05

    # Speed deviation vs expected RPM for state
    speed_dev_warn_pct: float = 8.0
    speed_dev_critical_pct: float = 15.0
    speed_dev_clear_pct: float = 5.0
    speed_stopped_warn_rpm: float = 30.0
    speed_stopped_clear_rpm: float = 10.0

    # Three-phase imbalance & phase loss
    voltage_imbalance_warn_pct: float = 3.0
    voltage_imbalance_critical_pct: float = 5.0
    voltage_imbalance_clear_pct: float = 1.5
    min_voltage_for_imbalance_v: float = 10.0

    current_imbalance_warn_pct: float = 10.0
    current_imbalance_critical_pct: float = 20.0
    current_imbalance_clear_pct: float = 5.0
    min_current_for_imbalance_a: float = 0.2
    min_current_for_imbalance_ratio: float = 0.05

    phase_loss_active_voltage_ratio: float = 0.50
    phase_loss_lost_voltage_ratio: float = 0.15
    phase_loss_clear_voltage_ratio: float = 0.75
    phase_loss_active_current_ratio: float = 0.30
    phase_loss_lost_current_ratio: float = 0.05
    phase_loss_clear_current_ratio: float = 0.15
