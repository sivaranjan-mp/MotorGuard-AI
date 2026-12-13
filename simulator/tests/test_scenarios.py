"""Deterministic unit and contract tests for MotorGuard AI simulator scenarios."""

from __future__ import annotations

import csv
import itertools
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from app.db.seed import build_demo_motor_profiles
from app.schemas.telemetry import TelemetryPayload
from simulator.profiles import DEFAULT_PROFILES
from simulator.runner import load_devices_file, run_simulation
from simulator.scenarios import (
    DeviceSimulationConfig,
    MotorSimulator,
    ScenarioName,
    parse_start_time,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "contracts" / "telemetry.schema.json"


def _schema_validator() -> Draft202012Validator:
    with SCHEMA_PATH.open("r", encoding="utf-8") as handle:
        schema = json.load(handle)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def test_default_profiles_match_backend_seed() -> None:
    """Simulator built-in motor profiles match backend seed parameters and thresholds."""
    seeded = {p["id"]: p for p in build_demo_motor_profiles()}
    assert set(DEFAULT_PROFILES.keys()) == set(seeded.keys())

    for profile_id, spec in DEFAULT_PROFILES.items():
        ref = seeded[profile_id]
        assert spec.motor_type == ref["motor_type"]
        assert spec.rated_voltage_v == ref["rated_voltage_v"]
        assert spec.rated_current_a == ref["rated_current_a"]
        assert spec.rated_frequency_hz == ref["rated_frequency_hz"]
        assert spec.rated_speed_rpm == ref["rated_speed_rpm"]
        assert spec.pole_count == ref["pole_count"]
        for key, th in spec.thresholds.items():
            ref_th = ref["thresholds"][key]
            assert th.unit == ref_th["unit"]
            assert th.warn_min == ref_th["warn_min"]
            assert th.warn_max == ref_th["warn_max"]
            assert th.critical_min == ref_th["critical_min"]
            assert th.critical_max == ref_th["critical_max"]


@pytest.mark.parametrize("scenario", list(ScenarioName))
def test_every_scenario_validates_against_schema_and_pydantic(
    scenario: ScenarioName,
    tmp_path: Path,
) -> None:
    """Every scenario produces payloads valid under JSON Schema & Pydantic without extra keys."""
    if scenario == ScenarioName.PHASE_LOSS:
        device_id, profile_id = "MG-DEV-002", "MG-MOTOR-002"
    else:
        device_id, profile_id = "MG-DEV-001", "MG-MOTOR-001"

    validator = _schema_validator()
    csv_path = tmp_path / f"{scenario.value}_gt.csv"
    jsonl_path = tmp_path / f"{scenario.value}_tel.jsonl"

    summary = run_simulation(
        [
            DeviceSimulationConfig(
                device_id=device_id, motor_profile_id=profile_id, scenario=scenario, seed=42
            )
        ],
        rate_hz=1.0,
        duration_s=20.0,
        ground_truth_csv=csv_path,
        telemetry_jsonl=jsonl_path,
        dry_run=True,
        sleep_between_ticks=False,
    )

    assert summary.total_ticks == 20
    lines = jsonl_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == summary.published_messages
    assert len(lines) > 0

    for line in lines:
        payload = json.loads(line)
        assert "simulated" not in payload
        assert "label" not in payload
        assert "scenario" not in payload
        validator.validate(payload)
        TelemetryPayload.model_validate(payload)

    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 20
    assert all(row["simulated"] == "true" for row in rows)
    assert all(row["device_id"] == device_id for row in rows)
    assert all(row["scenario"] == scenario.value for row in rows)


def test_same_seed_produces_byte_identical_outputs(tmp_path: Path) -> None:
    """Two runs with the same seed produce byte-identical telemetry JSONL and ground-truth CSV."""
    cfg = DeviceSimulationConfig(
        device_id="MG-DEV-001",
        motor_profile_id="MG-MOTOR-001",
        scenario=ScenarioName.BEARING_WEAR,
        seed=42,
    )

    gt1, tel1 = tmp_path / "run1_gt.csv", tmp_path / "run1_tel.jsonl"
    gt2, tel2 = tmp_path / "run2_gt.csv", tmp_path / "run2_tel.jsonl"

    run_simulation(
        [cfg],
        rate_hz=1.0,
        duration_s=15.0,
        ground_truth_csv=gt1,
        telemetry_jsonl=tel1,
        dry_run=True,
    )
    run_simulation(
        [cfg],
        rate_hz=1.0,
        duration_s=15.0,
        ground_truth_csv=gt2,
        telemetry_jsonl=tel2,
        dry_run=True,
    )

    assert gt1.read_bytes() == gt2.read_bytes()
    assert tel1.read_bytes() == tel2.read_bytes()


def test_normal_scenario_stays_near_rated_with_noise_and_load_variation() -> None:
    """Normal scenario stays within normal thresholds with realistic variation."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.NORMAL, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=60.0,
    )
    ticks = list(sim.generate())
    assert len(ticks) == 60
    assert all(t.label == "normal" for t in ticks)
    assert all(t.payload is not None and t.payload["alarm_state"] == "normal" for t in ticks)

    currents = [t.payload["measurements"]["current_a"]["value"] for t in ticks if t.payload]
    voltages = [t.payload["measurements"]["voltage_v"]["value"] for t in ticks if t.payload]
    assert statistics.stdev(currents) > 0.01
    assert 220.0 <= statistics.mean(voltages) <= 240.0
    assert 2.5 <= statistics.mean(currents) <= profile.rated_current_a


def test_overheating_scenario_monotonic_upward_trend() -> None:
    """Overheating scenario exhibits a monotonic upward temperature ramp into alarm."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.OVERHEATING, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=30.0,
    )
    ticks = list(sim.generate())
    temps = [t.payload["measurements"]["temperature_c"]["value"] for t in ticks if t.payload]
    assert all(b > a for a, b in itertools.pairwise(temps))
    assert temps[-1] > temps[0] + 35.0
    assert ticks[-1].payload is not None
    assert ticks[-1].payload["alarm_state"] == "critical"


def test_bearing_wear_scenario_rising_rms_kurtosis_crest_factor() -> None:
    """Bearing wear shows rising vibration RMS, kurtosis, and crest factor from synthetic signal."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.BEARING_WEAR, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=20.0,
    )
    ticks = list(sim.generate())
    rms_vals = [t.payload["measurements"]["vibration_rms_g"]["value"] for t in ticks if t.payload]
    cf_vals = [
        t.payload["measurements"]["vibration_crest_factor"]["value"] for t in ticks if t.payload
    ]
    kurt_vals = [
        t.payload["measurements"]["vibration_kurtosis"]["value"] for t in ticks if t.payload
    ]

    assert statistics.mean(rms_vals[-5:]) > statistics.mean(rms_vals[:5]) * 2.0
    assert statistics.mean(cf_vals[-5:]) > statistics.mean(cf_vals[:5]) + 2.0
    assert statistics.mean(kurt_vals[-5:]) > statistics.mean(kurt_vals[:5]) + 5.0


def test_overload_scenario_current_ramps_above_rated() -> None:
    """Overload scenario ramps current above rated_current_a into warning/critical."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.OVERLOAD, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=25.0,
    )
    ticks = list(sim.generate())
    currents = [t.payload["measurements"]["current_a"]["value"] for t in ticks if t.payload]
    assert currents[0] < profile.rated_current_a
    assert currents[-1] > profile.rated_current_a * 1.25
    assert statistics.mean(currents[-5:]) > statistics.mean(currents[:5])


def test_sensor_disconnect_scenario_temperature_fault_null() -> None:
    """Sensor disconnect sets temperature_c status='fault' and value=None."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig(
            "MG-DEV-001", "MG-MOTOR-001", ScenarioName.SENSOR_DISCONNECT, seed=42
        ),
        profile,
        rate_hz=1.0,
        duration_s=15.0,
    )
    ticks = list(sim.generate())
    temp_entries = [t.payload["measurements"]["temperature_c"] for t in ticks if t.payload]
    assert temp_entries[0]["status"] == "ok"
    assert temp_entries[0]["value"] is not None
    assert any(e["status"] == "fault" and e["value"] is None for e in temp_entries)
    assert temp_entries[-1] == {"value": None, "unit": "C", "status": "fault"}
    assert ticks[-1].label == "sensor_disconnect"


def test_rpm_stuck_scenario_frozen_rpm_with_varying_load() -> None:
    """RPM stuck keeps rpm completely frozen while load/current varies."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.RPM_STUCK, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=20.0,
    )
    ticks = list(sim.generate())
    rpms = [t.payload["measurements"]["rpm"]["value"] for t in ticks if t.payload]
    currents = [t.payload["measurements"]["current_a"]["value"] for t in ticks if t.payload]
    assert len(set(rpms)) == 1
    assert statistics.stdev(currents) > 0.3


def test_voltage_sag_scenario_drops_voltage_below_critical() -> None:
    """Voltage sag reduces supply voltage below critical_min during the sag window."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.VOLTAGE_SAG, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=20.0,
    )
    ticks = list(sim.generate())
    voltages = [t.payload["measurements"]["voltage_v"]["value"] for t in ticks if t.payload]
    crit_min = profile.thresholds["voltage_v"].critical_min
    assert crit_min is not None
    assert min(voltages) < crit_min
    assert max(voltages) > 220.0
    assert any(t.label == "voltage_sag" for t in ticks)


def test_phase_loss_is_three_phase_only_and_zeroes_one_phase() -> None:
    """Verify phase_loss rejects single-phase and zeroes L3 voltage/current on 3-phase."""
    with pytest.raises(ValueError, match="three-phase"):
        MotorSimulator(
            DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.PHASE_LOSS, seed=42),
            DEFAULT_PROFILES["MG-MOTOR-001"],
            rate_hz=1.0,
            duration_s=10.0,
        )

    profile = DEFAULT_PROFILES["MG-MOTOR-002"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-002", "MG-MOTOR-002", ScenarioName.PHASE_LOSS, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=15.0,
    )
    ticks = list(sim.generate())
    for tick in ticks:
        assert tick.payload is not None
        m = tick.payload["measurements"]
        assert m["voltage_v_l1"]["value"] > 380.0
        assert m["voltage_v_l2"]["value"] > 380.0
        assert m["voltage_v_l3"]["value"] < 5.0
        assert m["current_a_l1"]["value"] > profile.rated_current_a
        assert m["current_a_l2"]["value"] > profile.rated_current_a
        assert m["current_a_l3"]["value"] < 0.2


def test_comms_loss_stops_publishing_then_resumes() -> None:
    """comms_loss suppresses publishing in the middle window and resumes afterward."""
    profile = DEFAULT_PROFILES["MG-MOTOR-001"]
    sim = MotorSimulator(
        DeviceSimulationConfig("MG-DEV-001", "MG-MOTOR-001", ScenarioName.COMMS_LOSS, seed=42),
        profile,
        rate_hz=1.0,
        duration_s=10.0,
    )
    ticks = list(sim.generate())
    pub_flags = [t.publish for t in ticks]
    assert pub_flags[0] is True
    assert pub_flags[-1] is True
    assert any(not p for p in pub_flags)
    # Outage ticks are labeled comms_loss and carry no payload
    for tick in ticks:
        if not tick.publish:
            assert tick.payload is None
            assert tick.label == "comms_loss"


def test_cli_single_and_multi_device_deterministic_with_logs(tmp_path: Path) -> None:
    """Verify CLI supports single and --devices-file modes with deterministic CSV & logs."""
    devices_json = tmp_path / "devices.json"
    devices_json.write_text(
        json.dumps(
            [
                {
                    "device_id": "MG-DEV-001",
                    "motor_profile_id": "MG-MOTOR-001",
                    "scenario": "overheating",
                },
                {
                    "device_id": "MG-DEV-002",
                    "motor_profile_id": "MG-MOTOR-002",
                    "scenario": "phase_loss",
                },
            ]
        ),
        encoding="utf-8",
    )

    loaded = load_devices_file(devices_json, base_seed=42)
    assert len(loaded) == 2

    run_a = tmp_path / "run_a"
    run_b = tmp_path / "run_b"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)

    for out_dir in (run_a, run_b):
        cmd = [
            sys.executable,
            "-m",
            "simulator",
            "--devices-file",
            str(devices_json),
            "--rate-hz",
            "1",
            "--seed",
            "42",
            "--duration-s",
            "5",
            "--dry-run",
            "--output-dir",
            str(out_dir),
            "--output-jsonl",
            str(out_dir / "telemetry.jsonl"),
        ]
        proc = subprocess.run(
            cmd, cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False
        )
        assert proc.returncode == 0, proc.stderr

    assert (run_a / "ground_truth.csv").read_bytes() == (run_b / "ground_truth.csv").read_bytes()
    assert (run_a / "telemetry.jsonl").read_bytes() == (run_b / "telemetry.jsonl").read_bytes()

    log_lines = (run_a / "simulator.log").read_text(encoding="utf-8").splitlines()
    assert len(log_lines) >= 2
    for line in log_lines:
        entry: dict[str, Any] = json.loads(line)
        assert entry["simulated"] is True

    # Ensure parse_start_time handles explicit ISO UTC string cleanly
    assert parse_start_time("2026-12-12T09:00:00Z").isoformat() == "2026-12-12T09:00:00+00:00"
