"""Integration tests for PostgreSQL 16, Alembic migrations, and Mosquitto 2 ACLs.

These tests require live PostgreSQL 16 and Eclipse Mosquitto 2 instances
(e.g. brought up via `docker compose up -d`). They never substitute SQLite.
Set RUN_INTEGRATION_TESTS=1 with DATABASE_URL and MQTT_* environment variables
to execute.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from app.db.models import AuditLog, DeadLetter, Device, Event, MotorProfile, Telemetry, User
from app.db.seed import DEMO_THRESHOLD_NOTE, seed_motor_profiles
from app.db.session import create_db_engine, create_session_factory

BACKEND_DIR = Path(__file__).resolve().parents[1]
EXPECTED_TABLES = {
    "motor_profiles",
    "devices",
    "telemetry",
    "events",
    "users",
    "audit_log",
    "dead_letter",
}

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Requires live PostgreSQL 16 and Mosquitto 2 (set RUN_INTEGRATION_TESTS=1)",
    ),
]


def _run_alembic(*args: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


def _require_env(name: str) -> str:
    value = os.getenv(name)
    assert value, f"Environment variable {name} must be set for integration tests"
    return value


def test_alembic_upgrade_and_downgrade_roundtrip() -> None:
    """Verify alembic upgrade head and downgrade base produce clean schema/empty DB."""
    db_url = _require_env("DATABASE_URL")
    engine = create_db_engine(db_url)
    try:
        _run_alembic("downgrade", "base")
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) <= {"alembic_version"}

        _run_alembic("upgrade", "head")
        inspector = inspect(engine)
        assert EXPECTED_TABLES.issubset(set(inspector.get_table_names()))

        telemetry_indexes = {
            idx["name"] for idx in inspector.get_indexes("telemetry")
        }
        assert "ix_telemetry_device_id_ts_desc" in telemetry_indexes

        events_indexes = {idx["name"] for idx in inspector.get_indexes("events")}
        assert "ix_events_device_id_ts_desc" in events_indexes

        _run_alembic("downgrade", "base")
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) <= {"alembic_version"}

        _run_alembic("upgrade", "head")
    finally:
        engine.dispose()


def test_seed_and_crud_roundtrip_all_tables() -> None:
    """Insert and read back at least one row in every table on PostgreSQL."""
    db_url = _require_env("DATABASE_URL")
    _run_alembic("upgrade", "head")
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    ts_now = datetime(2026, 12, 12, 10, 0, 0, tzinfo=UTC)

    try:
        with session_factory() as session:
            seed_motor_profiles(session)
            seeded_mp = session.get(MotorProfile, "MG-MOTOR-001")
            assert seeded_mp is not None
            assert seeded_mp.thresholds["label"] == DEMO_THRESHOLD_NOTE

            # 1. motor_profiles
            if session.get(MotorProfile, "MG-MOTOR-999") is None:
                session.add(
                    MotorProfile(
                        id="MG-MOTOR-999",
                        motor_type="single_phase",
                        rated_voltage_v=230.0,
                        rated_current_a=4.0,
                        rated_frequency_hz=50.0,
                        rated_speed_rpm=1440.0,
                        pole_count=4,
                        duty_class="S1",
                        thresholds={"label": DEMO_THRESHOLD_NOTE},
                    )
                )
                session.commit()
            assert session.get(MotorProfile, "MG-MOTOR-999") is not None

            # 2. devices
            if session.get(Device, "MG-DEV-999") is None:
                session.add(
                    Device(
                        device_id="MG-DEV-999",
                        motor_profile_id="MG-MOTOR-999",
                        name="Test Bench Motor",
                        plant="Lab",
                        line="Bench-1",
                        machine="Rig-A",
                        firmware_version="1.0.0",
                        last_seen_at=ts_now,
                    )
                )
                session.commit()
            device = session.get(Device, "MG-DEV-999")
            assert device is not None
            assert device.motor_profile_id == "MG-MOTOR-999"

            # 3. users
            user = session.scalar(
                select(User).where(User.username == "integration_operator")
            )
            if user is None:
                user = User(
                    username="integration_operator",
                    password_hash="argon2id-test-hash-not-for-login",
                    role="operator",
                    is_active=True,
                )
                session.add(user)
                session.commit()
                session.refresh(user)
            assert user.id > 0

            # 4. telemetry + UNIQUE(device_id, ts) check
            existing_tel = session.scalar(
                select(Telemetry).where(
                    Telemetry.device_id == "MG-DEV-999",
                    Telemetry.ts == ts_now,
                )
            )
            if existing_tel is None:
                session.add(
                    Telemetry(
                        device_id="MG-DEV-999",
                        ts=ts_now,
                        state="running",
                        alarm_state="normal",
                        measurements={
                            "temperature_c": {"value": 42.0, "unit": "C", "status": "ok"}
                        },
                    )
                )
                session.commit()
            read_tel = session.scalar(
                select(Telemetry).where(
                    Telemetry.device_id == "MG-DEV-999",
                    Telemetry.ts == ts_now,
                )
            )
            assert read_tel is not None
            assert read_tel.measurements["temperature_c"]["value"] == 42.0

            session.add(
                Telemetry(
                    device_id="MG-DEV-999",
                    ts=ts_now,
                    state="running",
                    alarm_state="normal",
                    measurements={
                        "temperature_c": {"value": 42.0, "unit": "C", "status": "ok"}
                    },
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # 5. events
            event = Event(
                device_id="MG-DEV-999",
                ts=ts_now,
                category="motor_fault",
                severity="warning",
                code="OVER_TEMP_WARN",
                message="Simulated winding temperature advisory warning",
                details={"simulated": True, "temperature_c": 71.0},
                acknowledged_by=user.id,
                acknowledged_at=ts_now,
                reset_by=user.id,
                reset_at=ts_now,
            )
            session.add(event)
            session.commit()
            session.refresh(event)
            assert session.get(Event, event.id) is not None

            # ON DELETE RESTRICT prevents deleting referenced user
            session.delete(user)
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

            # 6. audit_log (including nullable user_id)
            audit = AuditLog(
                user_id=None,
                action="auth.login_failed",
                target="unknown_user",
                details={"reason": "invalid_credentials"},
            )
            session.add(audit)
            session.commit()
            session.refresh(audit)
            assert session.get(AuditLog, audit.id) is not None

            # 7. dead_letter
            dl = DeadLetter(
                topic="motorguard/v1/MG-DEV-999/telemetry",
                device_id="MG-DEV-999",
                payload_raw="{bad-json",
                reason="invalid_json",
            )
            session.add(dl)
            session.commit()
            session.refresh(dl)
            assert session.get(DeadLetter, dl.id) is not None
    finally:
        engine.dispose()


def _mqtt_connect_outcome(
    host: str,
    port: int,
    username: str | None,
    password: str | None,
) -> ReasonCode:
    done = threading.Event()
    outcome: dict[str, ReasonCode | None] = {"rc": None}

    def on_connect(
        _client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        outcome["rc"] = reason_code
        done.set()

    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        protocol=MQTTProtocolVersion.MQTTv5,
    )
    if username is not None:
        client.username_pw_set(username, password)
    client.on_connect = on_connect
    client.connect(host, port, keepalive=15)
    client.loop_start()
    try:
        assert done.wait(timeout=5.0), "Timed out waiting for MQTT CONNACK"
    finally:
        client.disconnect()
        client.loop_stop()
    assert outcome["rc"] is not None
    return outcome["rc"]


def test_mosquitto_auth_and_acl_enforcement() -> None:
    """Verify anonymous reject, bad password reject, and strict read/write ACLs."""
    host = os.getenv("MQTT_BROKER_HOST", "localhost")
    port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
    backend_user = _require_env("MQTT_BACKEND_USER")
    backend_password = _require_env("MQTT_BACKEND_PASSWORD")
    device_user = _require_env("MQTT_DEVICE_USER")
    device_password = _require_env("MQTT_DEVICE_PASSWORD")

    # 1. Anonymous rejected
    anon_rc = _mqtt_connect_outcome(host, port, None, None)
    assert anon_rc.is_failure

    # 2. Wrong password rejected
    bad_pw_rc = _mqtt_connect_outcome(host, port, device_user, "definitely_wrong_pw")
    assert bad_pw_rc.is_failure

    # 3. Device user cannot subscribe to telemetry
    sub_done = threading.Event()
    sub_rcs: list[ReasonCode] = []

    def on_dev_connect(
        client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        assert not reason_code.is_failure
        client.subscribe("motorguard/v1/+/telemetry", qos=1)

    def on_dev_subscribe(
        _client: mqtt.Client,
        _userdata: Any,
        _mid: int,
        reason_code_list: list[ReasonCode],
        _properties: Properties | None,
    ) -> None:
        sub_rcs.extend(reason_code_list)
        sub_done.set()

    dev_client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        protocol=MQTTProtocolVersion.MQTTv5,
    )
    dev_client.username_pw_set(device_user, device_password)
    dev_client.on_connect = on_dev_connect
    dev_client.on_subscribe = on_dev_subscribe
    dev_client.connect(host, port, keepalive=15)
    dev_client.loop_start()
    try:
        assert sub_done.wait(timeout=5.0), "Timed out waiting for SUBACK"
        assert sub_rcs and all(rc.is_failure for rc in sub_rcs)
    finally:
        dev_client.disconnect()
        dev_client.loop_stop()

    # 4. Backend user cannot publish
    pub_done = threading.Event()
    pub_rcs: list[ReasonCode] = []

    def on_backend_connect(
        client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        assert not reason_code.is_failure
        client.publish("motorguard/v1/MG-DEV-001/telemetry", payload="{}", qos=1)

    def on_backend_publish(
        _client: mqtt.Client,
        _userdata: Any,
        _mid: int,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        pub_rcs.append(reason_code)
        pub_done.set()

    backend_client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        protocol=MQTTProtocolVersion.MQTTv5,
    )
    backend_client.username_pw_set(backend_user, backend_password)
    backend_client.on_connect = on_backend_connect
    backend_client.on_publish = on_backend_publish
    backend_client.connect(host, port, keepalive=15)
    backend_client.loop_start()
    try:
        assert pub_done.wait(timeout=5.0), "Timed out waiting for PUBACK"
        assert pub_rcs and pub_rcs[0].is_failure
    finally:
        backend_client.disconnect()
        backend_client.loop_stop()
