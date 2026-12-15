"""Unit and API tests for the motor health decision-support indicator (Module 7)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings
from app.db.models import Telemetry
from app.db.seed import build_demo_motor_profiles
from app.health_score import (
    DEFAULT_INDICATOR_WEIGHTS,
    HealthScoreConfig,
    OpenEventInput,
    TelemetrySample,
    compute_motor_health_score,
    validate_indicator_weights,
)
from app.rules.types import MotorProfileData
from tests.db_test_utils import build_test_app_and_db, seed_api_fixtures


def _single_phase_profile() -> MotorProfileData:
    raw = build_demo_motor_profiles()[0]
    return MotorProfileData.from_dict(raw)


def _three_phase_profile() -> MotorProfileData:
    raw = build_demo_motor_profiles()[1]
    return MotorProfileData.from_dict(raw)


def _baseline_single_measurements() -> dict[str, dict[str, Any]]:
    return {
        "temperature_c": {"value": 42.0, "unit": "C", "status": "ok"},
        "current_a": {"value": 3.8, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.14, "unit": "g", "status": "ok"},
        "vibration_peak_g": {"value": 0.45, "unit": "g", "status": "ok"},
        "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
        "voltage_v": {"value": 230.0, "unit": "V", "status": "ok"},
        "frequency_hz": {"value": 50.0, "unit": "Hz", "status": "ok"},
    }


def _baseline_three_measurements() -> dict[str, dict[str, Any]]:
    return {
        "temperature_c": {"value": 45.0, "unit": "C", "status": "ok"},
        "current_a_l1": {"value": 9.8, "unit": "A", "status": "ok"},
        "current_a_l2": {"value": 9.8, "unit": "A", "status": "ok"},
        "current_a_l3": {"value": 9.8, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.14, "unit": "g", "status": "ok"},
        "vibration_peak_g": {"value": 0.45, "unit": "g", "status": "ok"},
        "rpm": {"value": 1470.0, "unit": "rpm", "status": "ok"},
        "voltage_v_l1": {"value": 400.0, "unit": "V", "status": "ok"},
        "voltage_v_l2": {"value": 400.0, "unit": "V", "status": "ok"},
        "voltage_v_l3": {"value": 400.0, "unit": "V", "status": "ok"},
        "frequency_hz": {"value": 50.0, "unit": "Hz", "status": "ok"},
    }


def _make_window(
    measurements_fn: Any,
    count: int = 5,
    start: datetime | None = None,
) -> list[TelemetrySample]:
    t0 = start or datetime(2026, 12, 14, 8, 0, 0, tzinfo=UTC)
    return [
        TelemetrySample(
            ts=t0 + timedelta(seconds=i * 5),
            measurements=measurements_fn(i),
            state="running",
        )
        for i in range(count)
    ]


def test_perfect_baseline_gives_score_near_100() -> None:
    profile_1p = _single_phase_profile()
    samples_1p = _make_window(lambda _i: _baseline_single_measurements(), count=5)
    res_1p = compute_motor_health_score(samples=samples_1p, profile=profile_1p)
    assert res_1p.score == pytest.approx(100.0)
    assert res_1p.confidence == pytest.approx(1.0)
    assert res_1p.missing_inputs == []
    assert res_1p.contributing_factors == []

    profile_3p = _three_phase_profile()
    samples_3p = _make_window(lambda _i: _baseline_three_measurements(), count=5)
    res_3p = compute_motor_health_score(samples=samples_3p, profile=profile_3p)
    assert res_3p.score == pytest.approx(100.0)
    assert res_3p.confidence == pytest.approx(1.0)
    assert res_3p.missing_inputs == []


@pytest.mark.parametrize(
    ("channel_key", "warn_val", "critical_val"),
    [
        ("temperature_c", 70.0, 85.0),
        ("current_a", 4.95, 5.6),
        ("vibration_rms_g", 0.45, 0.80),
        ("rpm", 1360.0, 1280.0),
        ("voltage_v", 207.0, 195.0),
        ("frequency_hz", 48.5, 47.0),
    ],
)
def test_each_indicator_at_critical_lowers_score_monotonically(
    channel_key: str,
    warn_val: float,
    critical_val: float,
) -> None:
    profile = _single_phase_profile()
    base_samples = _make_window(lambda _i: _baseline_single_measurements(), count=5)

    def _window_with_last(value: float) -> list[TelemetrySample]:
        rows = list(base_samples[:-1])
        m = _baseline_single_measurements()
        m[channel_key] = {**m[channel_key], "value": value}
        rows.append(
            TelemetrySample(
                ts=base_samples[-1].ts,
                measurements=m,
                state="running",
            )
        )
        return rows

    score_base = compute_motor_health_score(samples=base_samples, profile=profile).score
    score_warn = compute_motor_health_score(
        samples=_window_with_last(warn_val), profile=profile
    ).score
    score_crit = compute_motor_health_score(
        samples=_window_with_last(critical_val), profile=profile
    ).score

    assert score_base > score_warn > score_crit


def test_missing_sensor_lowers_confidence_not_score() -> None:
    profile = _single_phase_profile()
    full_samples = _make_window(lambda _i: _baseline_single_measurements(), count=5)
    full_res = compute_motor_health_score(samples=full_samples, profile=profile)

    def _missing_temp(_i: int) -> dict[str, dict[str, Any]]:
        m = _baseline_single_measurements()
        m["temperature_c"] = {"value": None, "unit": "C", "status": "fault"}
        return m

    missing_samples = _make_window(_missing_temp, count=5)
    sensor_event = OpenEventInput(
        category="sensor_fault",
        severity="warning",
        code="SENSOR_FAULT_TEMPERATURE_C",
        ts=missing_samples[-1].ts,
    )
    missing_res = compute_motor_health_score(
        samples=missing_samples,
        profile=profile,
        open_events=[sensor_event],
    )

    assert missing_res.score == pytest.approx(full_res.score)
    assert missing_res.confidence < full_res.confidence
    assert "temperature" in missing_res.missing_inputs


def test_short_history_lowers_confidence() -> None:
    profile = _single_phase_profile()
    short_samples = _make_window(lambda _i: _baseline_single_measurements(), count=1)
    res = compute_motor_health_score(samples=short_samples, profile=profile)
    assert res.confidence < 0.5
    assert res.score == pytest.approx(100.0)


def test_weights_not_summing_to_one_raise_error() -> None:
    bad_sum = {**DEFAULT_INDICATOR_WEIGHTS, "temperature": 0.50}
    with pytest.raises(ValueError, match=r"sum to 1\.0"):
        validate_indicator_weights(bad_sum)

    with pytest.raises(ValueError, match=r"sum to 1\.0"):
        HealthScoreConfig(weights=bad_sum)

    with pytest.raises(ValidationError, match=r"sum to 1\.0"):
        Settings(health_score_weights=bad_sum)

    negative = {**DEFAULT_INDICATOR_WEIGHTS, "temperature": -0.1, "current": 0.52}
    with pytest.raises(ValueError, match=r"in \[0\.0, 1\.0\]"):
        validate_indicator_weights(negative)

    missing_key = {k: v for k, v in DEFAULT_INDICATOR_WEIGHTS.items() if k != "rpm"}
    with pytest.raises(ValueError, match="Missing health score weight"):
        validate_indicator_weights(missing_key)


def test_penalties_for_events_duration_and_adverse_trend() -> None:
    profile = _single_phase_profile()
    t0 = datetime(2026, 12, 14, 8, 0, 0, tzinfo=UTC)

    # Sustained elevated temperature + rising adverse trend + open critical motor event
    samples: list[TelemetrySample] = []
    for i in range(6):
        m = _baseline_single_measurements()
        m["temperature_c"] = {"value": 68.0 + i * 2.5, "unit": "C", "status": "ok"}
        samples.append(TelemetrySample(ts=t0 + timedelta(seconds=i * 15), measurements=m))

    open_motor_event = OpenEventInput(
        category="motor_fault",
        severity="critical",
        code="THRESHOLD_TEMPERATURE_C",
        ts=t0,
    )
    res = compute_motor_health_score(
        samples=samples,
        profile=profile,
        open_events=[open_motor_event],
    )
    assert res.score < 70.0
    assert any("open events" in factor for factor in res.contributing_factors)
    assert any("duration above warn" in factor for factor in res.contributing_factors)
    assert any("adverse rising trend" in factor for factor in res.contributing_factors)


def test_deterministic_outputs_for_fixed_inputs() -> None:
    profile = _single_phase_profile()
    samples = _make_window(lambda _i: _baseline_single_measurements(), count=5)
    res1 = compute_motor_health_score(samples=samples, profile=profile)
    res2 = compute_motor_health_score(samples=samples, profile=profile)
    assert res1 == res2


def test_get_motor_endpoint_exposes_health_score_and_openapi_label() -> None:
    application, engine, session_factory = build_test_app_and_db()
    try:
        with session_factory() as session:
            seed_api_fixtures(session)
            t0 = datetime(2026, 12, 14, 9, 0, 0, tzinfo=UTC)
            for i in range(5):
                session.add(
                    Telemetry(
                        device_id="MG-DEV-002",
                        ts=t0 + timedelta(seconds=i * 5),
                        state="running",
                        alarm_state="normal",
                        measurements=_baseline_three_measurements(),
                    )
                )
            session.commit()

        with TestClient(application) as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "operator_user", "password": "OperatorPass123!"},
            )
            assert login.status_code == 200
            token = login.json()["access_token"]

            resp = client.get(
                "/api/v1/motors/MG-DEV-002",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert "health_score" in body
            hs = body["health_score"]
            assert hs["score"] == pytest.approx(100.0)
            assert hs["confidence"] == pytest.approx(1.0)
            assert hs["label"] == "decision-support indicator"
            assert isinstance(hs["contributing_factors"], list)
            assert isinstance(hs["missing_inputs"], list)

            # MG-DEV-001 has open warning event + elevated temps in seeded fixtures
            resp1 = client.get(
                "/api/v1/motors/MG-DEV-001",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert resp1.status_code == 200, resp1.text
            hs1 = resp1.json()["health_score"]
            assert hs1["score"] < 100.0
            assert len(hs1["contributing_factors"]) > 0

            openapi_resp = client.get("/openapi.json")
            assert openapi_resp.status_code == 200
            motor_op = openapi_resp.json()["paths"]["/api/v1/motors/{device_id}"]["get"]
            assert "decision-support indicator" in motor_op["description"].lower()
    finally:
        engine.dispose()
