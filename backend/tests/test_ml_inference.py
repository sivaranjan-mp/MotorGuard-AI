"""Tests for backend ML anomaly inference, DB persistence, and ANOMALY_SCORE_HIGH events."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import Event, Telemetry
from app.ingestion.processor import IngestionProcessor
from app.ml_inference import (
    ANOMALY_EVENT_CODE,
    ANOMALY_EVENT_MESSAGE,
    load_anomaly_detector,
)
from app.rules.config import RuleConfig
from tests.db_test_utils import build_test_app_and_db, seed_api_fixtures

REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_PATH = REPO_ROOT / "ml" / "artifacts" / "isolation_forest.joblib"
METADATA_PATH = REPO_ROOT / "ml" / "artifacts" / "isolation_forest_metadata.json"


def _normal_measurements(temp_c: float = 45.0) -> dict[str, dict[str, Any]]:
    return {
        "temperature_c": {"value": temp_c, "unit": "C", "status": "ok"},
        "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
        "frequency_hz": {"value": 50.0, "unit": "Hz", "status": "ok"},
        "voltage_v": {"value": 230.0, "unit": "V", "status": "ok"},
        "current_a": {"value": 3.85, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.125, "unit": "g", "status": "ok"},
        "vibration_peak_g": {"value": 0.40, "unit": "g", "status": "ok"},
        "vibration_crest_factor": {"value": 2.9, "unit": "", "status": "ok"},
        "vibration_kurtosis": {"value": 2.3, "unit": "", "status": "ok"},
    }


def _abnormal_measurements() -> dict[str, dict[str, Any]]:
    # Subtle multi-channel abnormal pattern that triggers ML anomaly detection without
    # necessarily tripping a single-channel critical rule yet, or alongside elevated metrics
    return {
        "temperature_c": {"value": 69.0, "unit": "C", "status": "ok"},
        "rpm": {"value": 1350.0, "unit": "rpm", "status": "ok"},
        "frequency_hz": {"value": 48.2, "unit": "Hz", "status": "ok"},
        "voltage_v": {"value": 205.0, "unit": "V", "status": "ok"},
        "current_a": {"value": 5.4, "unit": "A", "status": "ok"},
        "vibration_rms_g": {"value": 0.65, "unit": "g", "status": "ok"},
        "vibration_peak_g": {"value": 2.40, "unit": "g", "status": "ok"},
        "vibration_crest_factor": {"value": 4.9, "unit": "", "status": "ok"},
        "vibration_kurtosis": {"value": 6.2, "unit": "", "status": "ok"},
    }


def test_anomaly_detector_scores_normal_low_and_abnormal_high() -> None:
    detector = load_anomaly_detector(MODEL_PATH, METADATA_PATH)
    t0 = datetime(2026, 12, 14, 8, 0, 0, tzinfo=UTC)

    normal_win = [
        (t0 + timedelta(seconds=i), _normal_measurements())
        for i in range(8)
    ]
    normal_res = detector.score_window(normal_win)
    assert 0.0 <= normal_res.anomaly_score <= 1.0
    assert normal_res.is_anomalous is False

    abnormal_win = [
        (t0 + timedelta(seconds=i), _abnormal_measurements())
        for i in range(8)
    ]
    abnormal_res = detector.score_window(abnormal_win)
    assert 0.0 <= abnormal_res.anomaly_score <= 1.0
    assert abnormal_res.anomaly_score > normal_res.anomaly_score
    assert abnormal_res.is_anomalous is True


def test_ingestion_stores_anomaly_score_and_creates_advisory_event() -> None:
    detector = load_anomaly_detector(MODEL_PATH, METADATA_PATH)
    application, engine, session_factory = build_test_app_and_db()
    try:
        with session_factory() as session:
            seed_api_fixtures(session)

        processor = IngestionProcessor(
            session_factory,
            rule_config=RuleConfig(debounce_samples=10),
            anomaly_detector=detector,
            ml_window_size=6,
            ml_min_window_samples=5,
            ml_debounce_samples=2,
        )

        t0 = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
        # First 5 normal samples establish baseline window
        for i in range(5):
            ts = t0 + timedelta(seconds=i)
            payload = {
                "schema_version": "1.0",
                "device_id": "MG-DEV-001",
                "motor_profile_id": "MG-MOTOR-001",
                "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "state": "running",
                "firmware_version": "1.0.0",
                "alarm_state": "normal",
                "measurements": _normal_measurements(),
            }
            out = processor.process_message(
                "motorguard/v1/MG-DEV-001/telemetry",
                json.dumps(payload),
                now=ts,
            )
            assert out.accepted is True

        # Next 8 abnormal samples drive the rolling window anomalous and trip ANOMALY_SCORE_HIGH
        for i in range(5, 13):
            ts = t0 + timedelta(seconds=i)
            payload = {
                "schema_version": "1.0",
                "device_id": "MG-DEV-001",
                "motor_profile_id": "MG-MOTOR-001",
                "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "state": "running",
                "firmware_version": "1.0.0",
                "alarm_state": "normal",
                "measurements": _abnormal_measurements(),
            }
            out = processor.process_message(
                "motorguard/v1/MG-DEV-001/telemetry",
                json.dumps(payload),
                now=ts,
            )
            assert out.accepted is True

        with session_factory() as session:
            latest_tel = session.scalar(
                select(Telemetry)
                .where(Telemetry.device_id == "MG-DEV-001")
                .order_by(Telemetry.ts.desc())
                .limit(1)
            )
            assert latest_tel is not None
            assert latest_tel.anomaly_score is not None
            assert 0.5 <= latest_tel.anomaly_score <= 1.0

            ml_event = session.scalar(
                select(Event).where(
                    Event.device_id == "MG-DEV-001",
                    Event.code == ANOMALY_EVENT_CODE,
                    Event.cleared_at.is_(None),
                )
            )
            assert ml_event is not None
            assert ml_event.category == "motor_fault"
            assert ml_event.code == "ANOMALY_SCORE_HIGH"
            assert ml_event.message == ANOMALY_EVENT_MESSAGE
            assert ml_event.message == "possible abnormal pattern, inspection recommended"

        # Verify REST API exposes anomaly_score on telemetry endpoint
        with TestClient(application) as client:
            login = client.post(
                "/api/v1/auth/login",
                json={"username": "operator_user", "password": "OperatorPass123!"},
            )
            token = login.json()["access_token"]
            tel_resp = client.get(
                "/api/v1/motors/MG-DEV-001/telemetry?limit=5&order=desc",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert tel_resp.status_code == 200
            first_item = tel_resp.json()["items"][0]
            assert first_item["anomaly_score"] is not None
            assert 0.5 <= first_item["anomaly_score"] <= 1.0
    finally:
        engine.dispose()
