"""Deterministic unit integration between MotorSimulator scenarios and backend rules engine."""

from __future__ import annotations

from app.db.seed import build_demo_motor_profiles
from app.rules import (
    EventCategory,
    MotorProfileData,
    RuleConfig,
    RuleEvaluationState,
    evaluate_telemetry,
)
from app.schemas.telemetry import TelemetryPayload
from simulator.profiles import DEFAULT_PROFILES
from simulator.scenarios import DeviceSimulationConfig, MotorSimulator, ScenarioName


def _backend_profile(profile_id: str) -> MotorProfileData:
    profiles = {p["id"]: MotorProfileData.from_dict(p) for p in build_demo_motor_profiles()}
    return profiles[profile_id]


def _run_sim_through_rules(
    scenario: ScenarioName,
    *,
    device_id: str = "MG-DEV-001",
    profile_id: str = "MG-MOTOR-001",
    duration_s: float = 20.0,
) -> tuple[list[tuple[str, str, str, str]], str]:
    sim = MotorSimulator(
        DeviceSimulationConfig(device_id, profile_id, scenario, seed=42),
        DEFAULT_PROFILES[profile_id],
        rate_hz=1.0,
        duration_s=duration_s,
    )
    mp = _backend_profile(profile_id)
    cfg = RuleConfig()
    state = RuleEvaluationState()
    opened: list[tuple[str, str, str, str]] = []
    last_alarm = "normal"

    for tick in sim.generate():
        if not tick.publish or tick.payload is None:
            continue
        payload = TelemetryPayload.model_validate(tick.payload)
        res = evaluate_telemetry(payload, mp, state, cfg)
        state = res.next_state
        last_alarm = res.alarm_state.value
        for tr in res.transitions:
            if tr.action in ("open", "escalate"):
                opened.append((tr.action, tr.code, tr.category.value, tr.severity.value))
    return opened, last_alarm


def test_normal_scenario_triggers_zero_events() -> None:
    opened, alarm = _run_sim_through_rules(ScenarioName.NORMAL, duration_s=60.0)
    assert opened == []
    assert alarm == "normal"


def test_overheating_scenario_triggers_only_expected_motor_faults() -> None:
    opened, alarm = _run_sim_through_rules(ScenarioName.OVERHEATING, duration_s=15.0)
    codes = {code for _act, code, _cat, _sev in opened}
    categories = {cat for _act, _code, cat, _sev in opened}
    assert codes == {"THRESHOLD_TEMPERATURE_C", "TEMP_RISE_RATE_HIGH"}
    assert categories == {EventCategory.MOTOR_FAULT.value}
    assert alarm == "critical"


def test_sensor_disconnect_triggers_only_sensor_fault_and_no_motor_fault() -> None:
    opened, alarm = _run_sim_through_rules(ScenarioName.SENSOR_DISCONNECT, duration_s=15.0)
    assert len(opened) == 1
    assert opened[0] == ("open", "SENSOR_FAULT_TEMPERATURE_C", "sensor_fault", "warning")
    assert alarm == "warning"


def test_phase_loss_triggers_expected_three_phase_motor_faults_only() -> None:
    opened, alarm = _run_sim_through_rules(
        ScenarioName.PHASE_LOSS,
        device_id="MG-DEV-002",
        profile_id="MG-MOTOR-002",
        duration_s=10.0,
    )
    codes = {code for _act, code, _cat, _sev in opened}
    categories = {cat for _act, _code, cat, _sev in opened}
    assert codes == {
        "PHASE_LOSS",
        "VOLTAGE_IMBALANCE",
        "CURRENT_IMBALANCE",
        "THRESHOLD_VOLTAGE_V_L3",
        "THRESHOLD_CURRENT_A_L1",
        "THRESHOLD_CURRENT_A_L2",
    }
    assert categories == {EventCategory.MOTOR_FAULT.value}
    assert alarm == "critical"


def test_rpm_stuck_scenario_triggers_only_sensor_stuck_rpm() -> None:
    opened, alarm = _run_sim_through_rules(ScenarioName.RPM_STUCK, duration_s=20.0)
    assert len(opened) == 1
    assert opened[0] == ("open", "SENSOR_STUCK_RPM", "sensor_fault", "warning")
    assert alarm == "warning"
