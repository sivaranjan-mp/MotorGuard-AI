"""In-process end-to-end verification across simulator, rules, ML anomaly score, and REST API."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from scripts.e2e_compose_test import E2E_SCENARIO_SPECS, assert_scenarios_via_api
from simulator.profiles import load_profiles
from simulator.scenarios import DeviceSimulationConfig, MotorSimulator, ScenarioName

from app.core.security import UserRole, hash_password
from app.db.models import Device, User
from app.db.seed import seed_motor_profiles
from app.ingestion.processor import IngestionProcessor
from app.ml_inference import load_anomaly_detector
from tests.db_test_utils import build_test_app_and_db

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_e2e_five_scenarios_via_api() -> None:
    """Drive all 5 scenarios from MotorSimulator through IngestionProcessor + ML and assert API."""
    model_path = REPO_ROOT / "ml" / "artifacts" / "isolation_forest.joblib"
    metadata_path = REPO_ROOT / "ml" / "artifacts" / "isolation_forest_metadata.json"
    detector = load_anomaly_detector(model_path, metadata_path)

    application, engine, session_factory = build_test_app_and_db()
    try:
        with session_factory() as session:
            seed_motor_profiles(session)
            for spec in E2E_SCENARIO_SPECS:
                session.add(
                    Device(
                        device_id=spec.device_id,
                        motor_profile_id=spec.motor_profile_id,
                        name=f"{spec.scenario}-motor",
                        plant="E2E",
                        line="L1",
                        machine=spec.device_id,
                        firmware_version="1.0.0",
                    )
                )
            session.add(
                User(
                    username="e2e_admin",
                    password_hash=hash_password("E2eAdminPass123!"),
                    role=UserRole.ADMIN.value,
                    is_active=True,
                    all_devices_access=True,
                )
            )
            session.commit()

        processor = IngestionProcessor(
            session_factory,
            live_broker=application.state.live_broker,
            anomaly_detector=detector,
            ml_window_size=10,
            ml_min_window_samples=5,
            ml_debounce_samples=2,
        )
        profiles = load_profiles()
        start_ts = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)

        for spec in E2E_SCENARIO_SPECS:
            sim = MotorSimulator(
                DeviceSimulationConfig(
                    device_id=spec.device_id,
                    motor_profile_id=spec.motor_profile_id,
                    scenario=ScenarioName(spec.scenario),
                    seed=42,
                ),
                profiles[spec.motor_profile_id],
                rate_hz=1.0,
                duration_s=spec.duration_s,
                start_time=start_ts,
            )
            for tick in sim.generate():
                if not tick.publish or tick.payload is None:
                    continue
                outcome = processor.process_message(
                    f"motorguard/v1/{spec.device_id}/telemetry",
                    json.dumps(tick.payload).encode("utf-8"),
                )
                assert outcome.accepted is True

        with TestClient(application) as client:
            summary = assert_scenarios_via_api(
                client,
                username="e2e_admin",
                password="E2eAdminPass123!",
            )
        for name, item in summary.items():
            print(f"E2E_SCENARIO {name}: {item}")
        assert set(summary.keys()) == {
            "normal",
            "overheating",
            "sensor_disconnect",
            "phase_loss",
            "bearing_wear",
        }
    finally:
        engine.dispose()
