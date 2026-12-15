"""Comprehensive unit tests for the pure MotorGuard AI rules engine.

Every rule is tested for:
- trigger
- no-trigger
- debounce (condition must hold for N samples)
- hysteresis (clear threshold separate from trigger threshold)
- clear (clean closure and ability to re-trigger afterward)
- category rule (sensor_fault vs motor_fault; faulty sensor never causes motor_fault)
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.db.seed import build_demo_motor_profiles
from app.rules import (
    EventCategory,
    EventSeverity,
    MotorProfileData,
    RuleConfig,
    RuleEvaluationState,
    evaluate_telemetry,
)
from app.schemas.telemetry import AlarmState, TelemetryPayload

APP_DIR = Path(__file__).resolve().parents[1] / "app"
T0 = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)


def _demo_profile(profile_id: str) -> MotorProfileData:
    profiles = {p["id"]: MotorProfileData.from_dict(p) for p in build_demo_motor_profiles()}
    return profiles[profile_id]


def _make_payload(
    *,
    device_id: str = "MG-DEV-001",
    motor_profile_id: str = "MG-MOTOR-001",
    ts: datetime = T0,
    state: str = "running",
    alarm_state: str = "normal",
    measurements: dict[str, dict[str, Any]] | None = None,
) -> TelemetryPayload:
    default_1p: dict[str, dict[str, Any]] = {
        "temperature_c": {"value": 48.0, "unit": "C", "status": "ok"},
        "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
        "frequency_hz": {"value": 50.0, "unit": "Hz", "status": "ok"},
        "voltage_v": {"value": 230.0, "unit": "V", "status": "ok"},
        "current_a": {"value": 4.0, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.2, "unit": "g", "status": "ok"},
    }
    default_3p: dict[str, dict[str, Any]] = {
        "temperature_c": {"value": 50.0, "unit": "C", "status": "ok"},
        "rpm": {"value": 1470.0, "unit": "rpm", "status": "ok"},
        "frequency_hz": {"value": 50.0, "unit": "Hz", "status": "ok"},
        "voltage_v_l1": {"value": 400.0, "unit": "V", "status": "ok"},
        "voltage_v_l2": {"value": 400.0, "unit": "V", "status": "ok"},
        "voltage_v_l3": {"value": 400.0, "unit": "V", "status": "ok"},
        "current_a_l1": {"value": 10.0, "unit": "A", "status": "ok"},
        "current_a_l2": {"value": 10.0, "unit": "A", "status": "ok"},
        "current_a_l3": {"value": 10.0, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.2, "unit": "g", "status": "ok"},
    }
    base = default_3p if motor_profile_id == "MG-MOTOR-002" else default_1p
    if measurements is not None:
        base = {**base, **measurements}
    return TelemetryPayload.model_validate(
        {
            "schema_version": "1.0",
            "device_id": device_id,
            "motor_profile_id": motor_profile_id,
            "timestamp": ts,
            "state": state,
            "firmware_version": "1.0.0",
            "alarm_state": alarm_state,
            "measurements": base,
        }
    )


def _run_sequence(
    payloads: list[TelemetryPayload],
    profile: MotorProfileData,
    config: RuleConfig,
    initial_state: RuleEvaluationState | None = None,
) -> tuple[list[Any], RuleEvaluationState]:
    state = initial_state or RuleEvaluationState()
    results = []
    for p in payloads:
        res = evaluate_telemetry(p, profile, state, config)
        results.append(res)
        state = res.next_state
    return results, state


# ---------------------------------------------------------------------------
# Rule 1: Threshold rules (upper & lower limits, trigger, no-trigger, debounce,
# hysteresis, escalation, clear, no duplicate spam)
# ---------------------------------------------------------------------------


def test_threshold_upper_trigger_no_trigger_debounce_hysteresis_and_clear() -> None:
    profile = _demo_profile("MG-MOTOR-001")  # temperature_c: warn_max=70, critical_max=85
    cfg = RuleConfig(
        debounce_samples=3,
        clear_debounce_samples=1,
        threshold_hysteresis_fraction=0.05,
        temp_rise_warn_c_per_min=999.0,
        temp_rise_critical_c_per_min=999.0,
    )
    # clear_max = 70 - 0.05*70 = 66.5

    # No-trigger: 5 normal samples at 65 C
    normal_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=i),
            measurements={"temperature_c": {"value": 65.0, "unit": "C", "status": "ok"}},
        )
        for i in range(5)
    ]
    res_norm, state = _run_sequence(normal_seq, profile, cfg)
    assert all(len(r.transitions) == 0 for r in res_norm)
    assert res_norm[-1].alarm_state == AlarmState.NORMAL

    # Debounce: 2 samples >= 70 should NOT trigger, 3rd opens WARNING
    warn_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=5 + i),
            measurements={"temperature_c": {"value": 72.0, "unit": "C", "status": "ok"}},
        )
        for i in range(3)
    ]
    res_warn, state = _run_sequence(warn_seq, profile, cfg, state)
    assert res_warn[0].transitions == []
    assert res_warn[1].transitions == []
    assert len(res_warn[2].transitions) == 1
    tr_open = res_warn[2].transitions[0]
    assert tr_open.action == "open"
    assert tr_open.code == "THRESHOLD_TEMPERATURE_C"
    assert tr_open.category == EventCategory.MOTOR_FAULT
    assert tr_open.severity == EventSeverity.WARNING
    assert res_warn[2].alarm_state == AlarmState.WARNING

    # No duplicate spam when holding above warn_max, then escalate to CRITICAL after 3 samples >= 85
    crit_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=8 + i),
            measurements={"temperature_c": {"value": 86.0, "unit": "C", "status": "ok"}},
        )
        for i in range(4)
    ]
    res_crit, state = _run_sequence(crit_seq, profile, cfg, state)
    assert res_crit[0].transitions == []
    assert res_crit[1].transitions == []
    assert len(res_crit[2].transitions) == 1
    assert res_crit[2].transitions[0].action == "escalate"
    assert res_crit[2].transitions[0].severity == EventSeverity.CRITICAL
    assert res_crit[3].transitions == []  # no duplicate spam on 4th sample
    assert res_crit[3].alarm_state == AlarmState.CRITICAL

    # Hysteresis band: 68.0 C is below warn_max (70.0) but >= clear_max (66.5) -> must stay OPEN
    hyst_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=12 + i),
            measurements={"temperature_c": {"value": 68.0, "unit": "C", "status": "ok"}},
        )
        for i in range(3)
    ]
    res_hyst, state = _run_sequence(hyst_seq, profile, cfg, state)
    assert all(r.transitions == [] for r in res_hyst)
    assert res_hyst[-1].alarm_state == AlarmState.CRITICAL

    # Clear: 66.0 C < clear_max (66.5) -> clears cleanly
    res_clear = evaluate_telemetry(
        _make_payload(
            ts=T0 + timedelta(seconds=15),
            measurements={"temperature_c": {"value": 66.0, "unit": "C", "status": "ok"}},
        ),
        profile,
        state,
        cfg,
    )
    assert len(res_clear.transitions) == 1
    assert res_clear.transitions[0].action == "clear"
    assert res_clear.transitions[0].code == "THRESHOLD_TEMPERATURE_C"
    assert res_clear.alarm_state == AlarmState.NORMAL

    # Re-trigger after clear: 3 more samples >= 70 opens a fresh event
    reopen_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=16 + i),
            measurements={"temperature_c": {"value": 73.0, "unit": "C", "status": "ok"}},
        )
        for i in range(3)
    ]
    res_reopen, _ = _run_sequence(reopen_seq, profile, cfg, res_clear.next_state)
    assert res_reopen[0].transitions == []
    assert res_reopen[1].transitions == []
    assert len(res_reopen[2].transitions) == 1
    assert res_reopen[2].transitions[0].action == "open"
    assert res_reopen[2].transitions[0].code == "THRESHOLD_TEMPERATURE_C"


def test_threshold_lower_bound_trigger_hysteresis_and_clear() -> None:
    profile = _demo_profile("MG-MOTOR-001")  # voltage_v: warn_min=207, critical_min=195
    cfg = RuleConfig(debounce_samples=2, threshold_hysteresis_fraction=0.02)
    # clear_min = 207 + 207*0.02 = 211.14

    seq = [
        # 2 samples below critical_min (190 V) -> opens CRITICAL directly
        _make_payload(
            ts=T0,
            measurements={"voltage_v": {"value": 190.0, "unit": "V", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=1),
            measurements={"voltage_v": {"value": 190.0, "unit": "V", "status": "ok"}},
        ),
        # Hysteresis hold at 209 V (> warn_min 207, <= clear_min 211.14)
        _make_payload(
            ts=T0 + timedelta(seconds=2),
            measurements={"voltage_v": {"value": 209.0, "unit": "V", "status": "ok"}},
        ),
        # Clear at 215 V (> 211.14)
        _make_payload(
            ts=T0 + timedelta(seconds=3),
            measurements={"voltage_v": {"value": 215.0, "unit": "V", "status": "ok"}},
        ),
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    assert results[0].transitions == []
    assert results[1].transitions[0].action == "open"
    assert results[1].transitions[0].code == "THRESHOLD_VOLTAGE_V"
    assert results[1].transitions[0].severity == EventSeverity.CRITICAL
    assert results[2].transitions == []
    assert results[2].alarm_state == AlarmState.CRITICAL
    assert results[3].transitions[0].action == "clear"
    assert results[3].alarm_state == AlarmState.NORMAL


# ---------------------------------------------------------------------------
# Rule 2: Temperature rise rate (deg C / min)
# ---------------------------------------------------------------------------


def test_temperature_rise_rate_trigger_no_trigger_debounce_hysteresis_clear() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(
        debounce_samples=2,
        temp_rise_window_seconds=60.0,
        temp_rise_min_samples=3,
        temp_rise_min_elapsed_seconds=10.0,
        temp_rise_warn_c_per_min=4.0,
        temp_rise_critical_c_per_min=10.0,
        temp_rise_clear_c_per_min=2.0,
    )

    # No-trigger: steady temperature 46 -> 46.3 over 15s (1.2 C/min < 4.0)
    steady = [
        _make_payload(
            ts=T0 + timedelta(seconds=i * 5),
            measurements={"temperature_c": {"value": 46.0 + 0.1 * i, "unit": "C", "status": "ok"}},
        )
        for i in range(4)
    ]
    res_steady, state = _run_sequence(steady, profile, cfg)
    assert all(r.transitions == [] for r in res_steady)

    # Trigger: ramp at +12 C/min (+1.0 C every 5s) -> still below 70 C threshold
    # Window includes earlier steady points initially, so it opens WARNING and escalates CRITICAL
    ramp_temps = [47.0, 48.0, 49.0, 50.0, 51.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 58.0, 59.0]
    ramp_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=20 + i * 5),
            measurements={"temperature_c": {"value": t, "unit": "C", "status": "ok"}},
        )
        for i, t in enumerate(ramp_temps)
    ]
    res_ramp, state = _run_sequence(ramp_seq, profile, cfg, state)
    opened = [tr for r in res_ramp for tr in r.transitions if tr.action == "open"]
    assert len(opened) == 1  # debounced & no duplicate spam
    assert opened[0].code == "TEMP_RISE_RATE_HIGH"
    assert opened[0].category == EventCategory.MOTOR_FAULT
    assert res_ramp[-1].alarm_state == AlarmState.CRITICAL

    # Hysteresis: stabilize slightly so window slope drops to ~3 C/min (between clear=2 and warn=4)
    # Build a fresh state holding TEMP_RISE_RATE_HIGH open with slope ~3.0 C/min
    hyst_state = RuleEvaluationState()
    for i in range(6):
        # +0.25 C per 5s = 3.0 C/min
        hyst_state.temp_history.append((T0 + timedelta(seconds=i * 5), 50.0 + 0.25 * i))
    from app.rules.types import ConditionTracker

    hyst_state.conditions["TEMP_RISE_RATE_HIGH"] = ConditionTracker(
        consecutive_triggers=2,
        is_open=True,
        open_severity=EventSeverity.WARNING,
        open_category=EventCategory.MOTOR_FAULT,
    )
    res_hyst = evaluate_telemetry(
        _make_payload(
            ts=T0 + timedelta(seconds=30),
            measurements={"temperature_c": {"value": 51.5, "unit": "C", "status": "ok"}},
        ),
        profile,
        hyst_state,
        cfg,
    )
    assert res_hyst.transitions == []  # stays open in hysteresis band [2.0, 4.0)
    assert res_hyst.alarm_state == AlarmState.WARNING

    # Clear: hold flat temperature for > 60s so slope drops <= 2.0 C/min
    flat_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=35 + i * 10),
            measurements={"temperature_c": {"value": 51.5, "unit": "C", "status": "ok"}},
        )
        for i in range(8)
    ]
    res_flat, _ = _run_sequence(flat_seq, profile, cfg, res_hyst.next_state)
    cleared = [tr for r in res_flat for tr in r.transitions if tr.action == "clear"]
    assert len(cleared) == 1
    assert cleared[0].code == "TEMP_RISE_RATE_HIGH"
    assert res_flat[-1].alarm_state == AlarmState.NORMAL


# ---------------------------------------------------------------------------
# Rule 3: Sensor plausibility (status != ok, out of physical range, stuck, jumps)
# ---------------------------------------------------------------------------


def test_sensor_status_not_ok_debounce_clear_and_no_motor_fault() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(debounce_samples=3)

    # Trigger after 3 samples of status='fault'; clear when status='ok' returns
    seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=i),
            measurements={"temperature_c": {"value": None, "unit": "C", "status": "fault"}},
        )
        for i in range(4)
    ] + [
        _make_payload(
            ts=T0 + timedelta(seconds=4),
            measurements={"temperature_c": {"value": 48.0, "unit": "C", "status": "ok"}},
        )
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    assert results[0].transitions == []
    assert results[1].transitions == []
    assert len(results[2].transitions) == 1
    assert results[2].transitions[0].action == "open"
    assert results[2].transitions[0].code == "SENSOR_FAULT_TEMPERATURE_C"
    assert results[2].transitions[0].category == EventCategory.SENSOR_FAULT
    assert results[3].transitions == []  # no duplicate spam
    assert results[4].transitions[0].action == "clear"
    assert all(
        tr.category != EventCategory.MOTOR_FAULT
        for r in results
        for tr in r.transitions
    )


def test_sensor_out_of_physical_range_suppresses_motor_fault_and_has_hysteresis() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(debounce_samples=2)
    # temperature_c physical range [-40, 250], hysteresis_margin=2.0 -> clear <= 248

    # Value 300 C is BOTH out of physical range AND >> critical_max (85 C)!
    # Category rule: MUST produce ONLY sensor_fault, NEVER motor_fault!
    seq = [
        _make_payload(
            ts=T0,
            measurements={"temperature_c": {"value": 300.0, "unit": "C", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=1),
            measurements={"temperature_c": {"value": 300.0, "unit": "C", "status": "ok"}},
        ),
        # Drops to 249.0 C: inside hysteresis margin (248..250) -> stay open & faulty!
        _make_payload(
            ts=T0 + timedelta(seconds=2),
            measurements={"temperature_c": {"value": 249.0, "unit": "C", "status": "ok"}},
        ),
        # Drops to 50.0 C: clears out-of-range fault
        _make_payload(
            ts=T0 + timedelta(seconds=3),
            measurements={"temperature_c": {"value": 50.0, "unit": "C", "status": "ok"}},
        ),
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    assert results[0].transitions == []
    assert "temperature_c" in results[0].faulty_channels
    assert len(results[1].transitions) == 1
    assert results[1].transitions[0].code == "SENSOR_OUT_OF_RANGE_TEMPERATURE_C"
    assert results[1].transitions[0].category == EventCategory.SENSOR_FAULT
    assert results[2].transitions == []  # hysteresis holds
    assert "temperature_c" in results[2].faulty_channels
    assert results[3].transitions[0].action == "clear"
    assert results[3].transitions[0].code == "SENSOR_OUT_OF_RANGE_TEMPERATURE_C"
    # Verify ZERO motor_fault transitions occurred across entire sequence
    assert all(
        tr.category == EventCategory.SENSOR_FAULT
        for r in results
        for tr in r.transitions
    )


def test_sensor_implausible_jump_suppresses_motor_fault_and_clears() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(debounce_samples=2)

    # Normal anchor at 46 C, then jump to 130 C (84 C in 1s > 25 C/s) for 2 samples, then 46.5 C
    seq = [
        _make_payload(
            ts=T0,
            measurements={"temperature_c": {"value": 46.0, "unit": "C", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=1),
            measurements={"temperature_c": {"value": 130.0, "unit": "C", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=2),
            measurements={"temperature_c": {"value": 130.0, "unit": "C", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=3),
            measurements={"temperature_c": {"value": 46.5, "unit": "C", "status": "ok"}},
        ),
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    assert results[0].transitions == []
    assert results[1].transitions == []
    assert "temperature_c" in results[1].faulty_channels
    assert len(results[2].transitions) == 1
    assert results[2].transitions[0].code == "SENSOR_JUMP_TEMPERATURE_C"
    assert results[2].transitions[0].category == EventCategory.SENSOR_FAULT
    assert results[3].transitions[0].action == "clear"
    assert all(
        tr.category == EventCategory.SENSOR_FAULT
        for r in results
        for tr in r.transitions
    )


def test_sensor_rpm_stuck_while_current_varies_and_clears() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(debounce_samples=2, stuck_min_samples=4, stuck_window_samples=6)

    # Frozen RPM at 1440 while current swings 3.0 -> 4.8 A
    currents = [3.0, 3.5, 4.0, 4.5, 4.8]
    stuck_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=i),
            measurements={
                "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
                "current_a": {"value": c, "unit": "A", "status": "ok"},
            },
        )
        for i, c in enumerate(currents)
    ]
    results, state = _run_sequence(stuck_seq, profile, cfg)
    opened = [tr for r in results for tr in r.transitions if tr.action == "open"]
    assert len(opened) == 1
    assert opened[0].code == "SENSOR_STUCK_RPM"
    assert opened[0].category == EventCategory.SENSOR_FAULT

    # Hysteresis: tiny rpm variation 0.1 (<= stuck_rpm_clear_delta 0.5) keeps stuck open
    res_hyst = evaluate_telemetry(
        _make_payload(
            ts=T0 + timedelta(seconds=5),
            measurements={
                "rpm": {"value": 1440.1, "unit": "rpm", "status": "ok"},
                "current_a": {"value": 4.2, "unit": "A", "status": "ok"},
            },
        ),
        profile,
        state,
        cfg,
    )
    assert res_hyst.transitions == []
    assert "rpm" in res_hyst.faulty_channels

    # Clear: RPM changes significantly (> 0.5 rpm)
    res_clear = evaluate_telemetry(
        _make_payload(
            ts=T0 + timedelta(seconds=6),
            measurements={
                "rpm": {"value": 1435.0, "unit": "rpm", "status": "ok"},
                "current_a": {"value": 4.3, "unit": "A", "status": "ok"},
            },
        ),
        profile,
        res_hyst.next_state,
        cfg,
    )
    assert len(res_clear.transitions) == 1
    assert res_clear.transitions[0].action == "clear"
    assert res_clear.transitions[0].code == "SENSOR_STUCK_RPM"


def test_sensor_stuck_does_not_trigger_when_current_is_also_steady() -> None:
    profile = _demo_profile("MG-MOTOR-001")
    cfg = RuleConfig(debounce_samples=2, stuck_min_samples=4)
    steady_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=i),
            measurements={
                "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
                "current_a": {"value": 4.0, "unit": "A", "status": "ok"},
            },
        )
        for i in range(6)
    ]
    results, _ = _run_sequence(steady_seq, profile, cfg)
    assert all(r.transitions == [] for r in results)


# ---------------------------------------------------------------------------
# Rule 4: Speed deviation vs expected RPM for state
# ---------------------------------------------------------------------------


def test_speed_deviation_running_stopped_and_hysteresis() -> None:
    profile = _demo_profile("MG-MOTOR-001")  # rated_speed_rpm = 1440
    cfg = RuleConfig(
        debounce_samples=2,
        speed_dev_warn_pct=8.0,
        speed_dev_critical_pct=15.0,
        speed_dev_clear_pct=5.0,
        speed_stopped_warn_rpm=30.0,
        speed_stopped_clear_rpm=10.0,
    )

    # No-trigger during normal running (1440 -> 0% deviation) and starting (1000 rpm)
    res_start = evaluate_telemetry(
        _make_payload(
            ts=T0,
            state="starting",
            measurements={"rpm": {"value": 900.0, "unit": "rpm", "status": "ok"}},
        ),
        profile,
        None,
        cfg,
    )
    assert res_start.transitions == []

    # Trigger while running: 1320 rpm = 8.33% deviation (>= 8% warn)
    seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=1),
            state="running",
            measurements={"rpm": {"value": 1320.0, "unit": "rpm", "status": "ok"}},
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=2),
            state="running",
            measurements={"rpm": {"value": 1320.0, "unit": "rpm", "status": "ok"}},
        ),
        # Hysteresis: 1350 rpm = 6.25% deviation (between clear=5% and warn=8%)
        # Note: threshold clear_min is 1360 + 27.2 = 1387.2, so both stay open in hysteresis!
        _make_payload(
            ts=T0 + timedelta(seconds=3),
            state="running",
            measurements={"rpm": {"value": 1350.0, "unit": "rpm", "status": "ok"}},
        ),
        # Clear: 1410 rpm = 2.08% deviation (<= 5%) and > threshold clear_min
        _make_payload(
            ts=T0 + timedelta(seconds=4),
            state="running",
            measurements={"rpm": {"value": 1410.0, "unit": "rpm", "status": "ok"}},
        ),
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    assert any(
        tr.action == "open"
        and tr.code == "SPEED_DEVIATION"
        and tr.category == EventCategory.MOTOR_FAULT
        for tr in results[1].transitions
    )
    assert results[2].transitions == []  # hysteresis hold
    assert any(
        tr.action == "clear" and tr.code == "SPEED_DEVIATION"
        for tr in results[3].transitions
    )

    # Stopped state with nonzero shaft rotation (50 rpm >= 30) -> opens, clears <= 10
    stopped_seq = [
        _make_payload(
            ts=T0 + timedelta(seconds=10),
            state="stopped",
            measurements={
                "rpm": {"value": 50.0, "unit": "rpm", "status": "ok"},
                "voltage_v": {"value": 0.0, "unit": "V", "status": "ok"},
                "current_a": {"value": 0.0, "unit": "A", "status": "ok"},
                "frequency_hz": {"value": 0.0, "unit": "Hz", "status": "ok"},
            },
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=11),
            state="stopped",
            measurements={
                "rpm": {"value": 50.0, "unit": "rpm", "status": "ok"},
                "voltage_v": {"value": 0.0, "unit": "V", "status": "ok"},
                "current_a": {"value": 0.0, "unit": "A", "status": "ok"},
                "frequency_hz": {"value": 0.0, "unit": "Hz", "status": "ok"},
            },
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=12),
            state="stopped",
            measurements={
                "rpm": {"value": 20.0, "unit": "rpm", "status": "ok"},  # hysteresis 10..30
                "voltage_v": {"value": 0.0, "unit": "V", "status": "ok"},
                "current_a": {"value": 0.0, "unit": "A", "status": "ok"},
                "frequency_hz": {"value": 0.0, "unit": "Hz", "status": "ok"},
            },
        ),
        _make_payload(
            ts=T0 + timedelta(seconds=13),
            state="stopped",
            measurements={
                "rpm": {"value": 5.0, "unit": "rpm", "status": "ok"},  # clear <= 10
                "voltage_v": {"value": 0.0, "unit": "V", "status": "ok"},
                "current_a": {"value": 0.0, "unit": "A", "status": "ok"},
                "frequency_hz": {"value": 0.0, "unit": "Hz", "status": "ok"},
            },
        ),
    ]
    res_stopped, _ = _run_sequence(stopped_seq, profile, cfg)
    assert any(
        tr.action == "open" and tr.code == "SPEED_DEVIATION"
        for tr in res_stopped[1].transitions
    )
    assert not any(tr.code == "SPEED_DEVIATION" for tr in res_stopped[2].transitions)
    assert any(
        tr.action == "clear" and tr.code == "SPEED_DEVIATION"
        for tr in res_stopped[3].transitions
    )


# ---------------------------------------------------------------------------
# Rule 5: Three-phase imbalance & phase loss
# ---------------------------------------------------------------------------


def test_three_phase_imbalance_and_phase_loss_trigger_hysteresis_and_clear() -> None:
    profile = _demo_profile("MG-MOTOR-002")  # three_phase, 400V, 11.5A
    cfg = RuleConfig(debounce_samples=2)

    # No-trigger on balanced 3-phase
    balanced = [
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=i),
        )
        for i in range(3)
    ]
    res_bal, state = _run_sequence(balanced, profile, cfg)
    assert all(r.transitions == [] for r in res_bal)

    # Trigger voltage imbalance (~4%, still above warn_min=360V -> only VOLTAGE_IMBALANCE!)
    # Mean = 400, L1=416, L2=392, L3=392 -> max_dev=16 -> 4.0% (>= 3.0% warn, < 5.0% crit)
    v_imb_seq = [
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=3 + i),
            measurements={
                "voltage_v_l1": {"value": 416.0, "unit": "V", "status": "ok"},
                "voltage_v_l2": {"value": 392.0, "unit": "V", "status": "ok"},
                "voltage_v_l3": {"value": 392.0, "unit": "V", "status": "ok"},
            },
        )
        for i in range(2)
    ]
    res_vimb, state = _run_sequence(v_imb_seq, profile, cfg, state)
    assert [tr.code for tr in res_vimb[1].transitions] == ["VOLTAGE_IMBALANCE"]
    assert res_vimb[1].transitions[0].severity == EventSeverity.WARNING

    # Hysteresis: 2.0% voltage imbalance (between clear=1.5% and warn=3.0%) stays open
    res_vhyst = evaluate_telemetry(
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=5),
            measurements={
                "voltage_v_l1": {"value": 408.0, "unit": "V", "status": "ok"},
                "voltage_v_l2": {"value": 396.0, "unit": "V", "status": "ok"},
                "voltage_v_l3": {"value": 396.0, "unit": "V", "status": "ok"},
            },
        ),
        profile,
        state,
        cfg,
    )
    assert res_vhyst.transitions == []

    # Clear: 0.5% imbalance (<= 1.5%)
    res_vclear = evaluate_telemetry(
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=6),
            measurements={
                "voltage_v_l1": {"value": 402.0, "unit": "V", "status": "ok"},
                "voltage_v_l2": {"value": 399.0, "unit": "V", "status": "ok"},
                "voltage_v_l3": {"value": 399.0, "unit": "V", "status": "ok"},
            },
        ),
        profile,
        res_vhyst.next_state,
        cfg,
    )
    assert [tr.code for tr in res_vclear.transitions] == ["VOLTAGE_IMBALANCE"]
    assert res_vclear.transitions[0].action == "clear"

    # Current imbalance (~15% warn, < 12.6A threshold so only CURRENT_IMBALANCE)
    i_imb_seq = [
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=7 + i),
            measurements={
                "rpm": {"value": 1470.0 + i, "unit": "rpm", "status": "ok"},
                "current_a_l1": {"value": 11.5, "unit": "A", "status": "ok"},
                "current_a_l2": {"value": 9.25, "unit": "A", "status": "ok"},
                "current_a_l3": {"value": 9.25, "unit": "A", "status": "ok"},
            },
        )
        for i in range(2)
    ]
    res_iimb, state = _run_sequence(i_imb_seq, profile, cfg, res_vclear.next_state)
    assert [tr.code for tr in res_iimb[1].transitions] == ["CURRENT_IMBALANCE"]

    # Phase loss: L3 voltage=0.5V, L3 current=0.02A
    phase_loss_seq = [
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=9 + i),
            measurements={
                "rpm": {"value": 1465.0 + i, "unit": "rpm", "status": "ok"},
                "voltage_v_l1": {"value": 400.0, "unit": "V", "status": "ok"},
                "voltage_v_l2": {"value": 400.0, "unit": "V", "status": "ok"},
                "voltage_v_l3": {"value": 0.5, "unit": "V", "status": "ok"},
                "current_a_l1": {"value": 15.5, "unit": "A", "status": "ok"},
                "current_a_l2": {"value": 15.5, "unit": "A", "status": "ok"},
                "current_a_l3": {"value": 0.02, "unit": "A", "status": "ok"},
            },
        )
        for i in range(2)
    ]
    res_pl, state = _run_sequence(phase_loss_seq, profile, cfg, state)
    pl_opened = {tr.code for tr in res_pl[1].transitions if tr.action == "open"}
    assert "PHASE_LOSS" in pl_opened
    assert "VOLTAGE_IMBALANCE" in pl_opened
    assert res_pl[1].alarm_state == AlarmState.CRITICAL

    # Hysteresis: L3 recovers partially to 250V (< 75% of 400 = 300V), PHASE_LOSS stays open
    res_pl_hyst = evaluate_telemetry(
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=11),
            measurements={
                "rpm": {"value": 1468.0, "unit": "rpm", "status": "ok"},
                "voltage_v_l1": {"value": 400.0, "unit": "V", "status": "ok"},
                "voltage_v_l2": {"value": 400.0, "unit": "V", "status": "ok"},
                "voltage_v_l3": {"value": 250.0, "unit": "V", "status": "ok"},
                "current_a_l1": {"value": 10.0, "unit": "A", "status": "ok"},
                "current_a_l2": {"value": 10.0, "unit": "A", "status": "ok"},
                "current_a_l3": {"value": 6.0, "unit": "A", "status": "ok"},
            },
        ),
        profile,
        state,
        cfg,
    )
    assert not any(
        tr.code == "PHASE_LOSS" and tr.action == "clear"
        for tr in res_pl_hyst.transitions
    )

    # Clear: balanced 400V / 10A
    res_pl_clear = evaluate_telemetry(
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=12),
            measurements={"rpm": {"value": 1472.0, "unit": "rpm", "status": "ok"}},
        ),
        profile,
        res_pl_hyst.next_state,
        cfg,
    )
    assert any(
        tr.code == "PHASE_LOSS" and tr.action == "clear"
        for tr in res_pl_clear.transitions
    )
    assert res_pl_clear.alarm_state == AlarmState.NORMAL


def test_faulty_three_phase_sensor_does_not_trigger_phase_loss_or_imbalance() -> None:
    profile = _demo_profile("MG-MOTOR-002")
    cfg = RuleConfig(debounce_samples=2)
    seq = [
        _make_payload(
            motor_profile_id="MG-MOTOR-002",
            device_id="MG-DEV-002",
            ts=T0 + timedelta(seconds=i),
            measurements={
                "voltage_v_l3": {"value": None, "unit": "V", "status": "fault"},
            },
        )
        for i in range(3)
    ]
    results, _ = _run_sequence(seq, profile, cfg)
    all_transitions = [tr for r in results for tr in r.transitions]
    assert len(all_transitions) == 1
    assert all_transitions[0].category == EventCategory.SENSOR_FAULT
    assert all_transitions[0].code == "SENSOR_FAULT_VOLTAGE_V_L3"


# ---------------------------------------------------------------------------
# Purity, immutability, and hard limits verification
# ---------------------------------------------------------------------------


def test_rules_engine_purity_and_no_mqtt_publish_hard_limit() -> None:
    """Verify rules engine has no DB imports and backend app never publishes to MQTT."""
    state = RuleEvaluationState()
    profile = _demo_profile("MG-MOTOR-001")
    res = evaluate_telemetry(_make_payload(), profile, state, RuleConfig())
    assert state.temp_history == res.next_state.temp_history or state is not res.next_state
    assert len(state.last_valid) == 0  # caller state was NOT mutated

    # AST scan: zero sqlalchemy imports in app/rules, zero .publish() calls anywhere in app/
    rules_files = list((APP_DIR / "rules").glob("*.py"))
    assert rules_files
    for py_file in rules_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("sqlalchemy")
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("sqlalchemy")

    for py_file in APP_DIR.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr != "publish", (
                    f"Forbidden MQTT publish() call found in {py_file}"
                )
