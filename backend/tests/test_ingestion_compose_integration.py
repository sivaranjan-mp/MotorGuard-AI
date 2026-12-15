"""End-to-end Docker Compose integration tests for MQTT ingestion and the rules engine.

Starts (or connects to) the Compose stack (PostgreSQL 16 + Mosquitto 2 + backend),
runs simulator scenarios (`overheating`, `sensor_disconnect`, `phase_loss`), verifies
expected events and absence of unexpected events, verifies malformed/unregistered
messages land in `dead_letter`, and verifies duplicate idempotency & offline events.

Set RUN_INTEGRATION_TESTS=1 to execute.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion, MQTTProtocolVersion
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import DeadLetter, Device, Event, Telemetry
from app.db.seed import seed_motor_profiles
from app.db.session import create_db_engine, create_session_factory
from app.ingestion.processor import IngestionProcessor

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Requires Docker Compose stack (set RUN_INTEGRATION_TESTS=1)",
    ),
]


def _require_env(name: str) -> str:
    value = os.getenv(name)
    assert value, f"Environment variable {name} must be set for integration tests"
    return value


def _run_compose(*args: str) -> subprocess.CompletedProcess[str]:
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        pytest.fail(
            "Docker CLI ('docker') was not found on PATH. "
            "Install Docker Desktop (or set COMPOSE_SKIP_LIFECYCLE=1 against a running stack)."
        )
    return subprocess.run(
        [docker_bin, "compose", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )


def _wait_for_backend_health(base_url: str, timeout_s: float = 60.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/health", timeout=2.0)
            if resp.status_code == 200 and resp.json().get("status") == "ok":
                return
        except Exception:
            pass
        time.sleep(1.0)
    raise TimeoutError(f"Backend at {base_url}/health did not become healthy within {timeout_s}s")


def _wait_for_telemetry_count(
    session_factory: sessionmaker[Session],
    device_id: str,
    expected_min: int,
    timeout_s: float = 20.0,
) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with session_factory() as session:
            count = session.scalar(
                select(func.count()).select_from(Telemetry).where(Telemetry.device_id == device_id)
            )
            if (count or 0) >= expected_min:
                return
        time.sleep(0.25)
    raise TimeoutError(
        f"Timed out waiting for >= {expected_min} telemetry rows for device '{device_id}'"
    )


def _wait_for_dead_letter_row(
    session_factory: sessionmaker[Session],
    *,
    reason_substring: str,
    timeout_s: float = 10.0,
) -> DeadLetter:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with session_factory() as session:
            rows = list(
                session.scalars(select(DeadLetter).order_by(DeadLetter.id.desc())).all()
            )
            for row in rows:
                if reason_substring in row.reason:
                    return row
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for dead_letter with reason '{reason_substring}'")


def _publish_raw_mqtt(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    topic: str,
    payload: str,
) -> None:
    connected = threading.Event()
    client = mqtt.Client(
        callback_api_version=CallbackAPIVersion.VERSION2,
        client_id="motorguard-test-raw-pub",
        protocol=MQTTProtocolVersion.MQTTv5,
    )
    client.username_pw_set(username, password)

    def on_connect(
        _client: mqtt.Client,
        _userdata: Any,
        _flags: mqtt.ConnectFlags,
        reason_code: ReasonCode,
        _properties: Properties | None,
    ) -> None:
        assert not reason_code.is_failure
        connected.set()

    client.on_connect = on_connect
    client.connect(host, port, keepalive=15)
    client.loop_start()
    try:
        assert connected.wait(timeout=5.0), "Timed out connecting raw MQTT publisher"
        info = client.publish(topic, payload=payload, qos=1, retain=False)
        info.wait_for_publish(timeout=5.0)
    finally:
        client.disconnect()
        client.loop_stop()


def _run_simulator_scenario(
    *,
    device_id: str,
    profile_id: str,
    scenario: str,
    duration_s: float,
    output_dir: Path,
    broker_host: str,
    broker_port: int,
    device_user: str,
    device_password: str,
) -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    cmd = [
        sys.executable,
        "-m",
        "simulator",
        "--device",
        device_id,
        "--profile",
        profile_id,
        "--scenario",
        scenario,
        "--rate-hz",
        "1",
        "--duration-s",
        str(duration_s),
        "--seed",
        "42",
        "--start-time",
        "now",
        "--fast",
        "--broker-host",
        broker_host,
        "--broker-port",
        str(broker_port),
        "--mqtt-user",
        device_user,
        "--mqtt-password",
        device_password,
        "--output-dir",
        str(output_dir),
    ]
    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Simulator failed ({scenario}):\n{proc.stderr}"


def test_compose_stack_ingestion_scenarios_and_dead_letter(tmp_path: Path) -> None:
    """Start Compose stack, run simulator scenarios, and verify DB events & dead_letter."""
    skip_compose = os.getenv("COMPOSE_SKIP_LIFECYCLE") == "1"
    started_compose = False

    if not skip_compose:
        up = _run_compose("up", "-d", "--build", "--wait")
        assert up.returncode == 0, f"docker compose up failed:\n{up.stdout}\n{up.stderr}"
        started_compose = True

        mig = _run_compose("exec", "-T", "backend", "alembic", "upgrade", "head")
        assert mig.returncode == 0, f"alembic upgrade head failed:\n{mig.stderr}"

        seed = _run_compose("exec", "-T", "backend", "python", "-m", "app.db.seed")
        assert seed.returncode == 0, f"seed failed:\n{seed.stderr}"

    try:
        backend_port = os.getenv("BACKEND_PORT", "8000")
        _wait_for_backend_health(f"http://127.0.0.1:{backend_port}")

        db_url = _require_env("DATABASE_URL")
        broker_host = os.getenv("MQTT_BROKER_HOST", "127.0.0.1")
        broker_port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
        device_user = _require_env("MQTT_DEVICE_USER")
        device_password = _require_env("MQTT_DEVICE_PASSWORD")

        engine = create_db_engine(db_url)
        session_factory = create_session_factory(engine)

        try:
            # Ensure motor profiles & registered devices exist, clean previous test artifacts
            with session_factory() as session:
                seed_motor_profiles(session)
                for dev_id, mp_id, name in [
                    ("MG-DEV-001", "MG-MOTOR-001", "Pump-1"),
                    ("MG-DEV-002", "MG-MOTOR-002", "Compressor-2"),
                    ("MG-DEV-003", "MG-MOTOR-001", "Fan-3"),
                    ("MG-DEV-004", "MG-MOTOR-001", "Conveyor-4"),
                ]:
                    dev = session.get(Device, dev_id)
                    if dev is None:
                        session.add(
                            Device(
                                device_id=dev_id,
                                motor_profile_id=mp_id,
                                name=name,
                                plant="Plant-A",
                                line="Line-1",
                                machine="Station-1",
                                firmware_version="1.0.0",
                            )
                        )
                    else:
                        dev.status = "unknown"
                        dev.alarm_state = "normal"
                        dev.last_seen_at = None
                test_devices = ["MG-DEV-001", "MG-DEV-002", "MG-DEV-003", "MG-DEV-004"]
                session.execute(delete(Event).where(Event.device_id.in_(test_devices)))
                session.execute(delete(Telemetry).where(Telemetry.device_id.in_(test_devices)))
                session.execute(delete(DeadLetter))
                session.commit()

            # 1. Scenario: overheating -> THRESHOLD_TEMPERATURE_C + TEMP_RISE_RATE_HIGH
            _run_simulator_scenario(
                device_id="MG-DEV-001",
                profile_id="MG-MOTOR-001",
                scenario="overheating",
                duration_s=15.0,
                output_dir=tmp_path / "overheating",
                broker_host=broker_host,
                broker_port=broker_port,
                device_user=device_user,
                device_password=device_password,
            )
            _wait_for_telemetry_count(session_factory, "MG-DEV-001", 15)
            time.sleep(0.5)

            with session_factory() as session:
                ev_rows = session.scalars(
                    select(Event).where(Event.device_id == "MG-DEV-001")
                ).all()
                codes = {e.code for e in ev_rows}
                assert codes == {"THRESHOLD_TEMPERATURE_C", "TEMP_RISE_RATE_HIGH"}
                assert all(e.category == "motor_fault" for e in ev_rows)
                assert any(
                    e.code == "THRESHOLD_TEMPERATURE_C" and e.severity == "critical"
                    for e in ev_rows
                )
                dev1 = session.get(Device, "MG-DEV-001")
                assert dev1 is not None and dev1.last_seen_at is not None

            # 2. Scenario: sensor_disconnect -> ONLY SENSOR_FAULT_TEMPERATURE_C (zero motor_fault!)
            _run_simulator_scenario(
                device_id="MG-DEV-003",
                profile_id="MG-MOTOR-001",
                scenario="sensor_disconnect",
                duration_s=15.0,
                output_dir=tmp_path / "sensor_disconnect",
                broker_host=broker_host,
                broker_port=broker_port,
                device_user=device_user,
                device_password=device_password,
            )
            _wait_for_telemetry_count(session_factory, "MG-DEV-003", 15)
            time.sleep(0.5)

            with session_factory() as session:
                ev_rows = session.scalars(
                    select(Event).where(Event.device_id == "MG-DEV-003")
                ).all()
                assert len(ev_rows) == 1
                assert ev_rows[0].code == "SENSOR_FAULT_TEMPERATURE_C"
                assert ev_rows[0].category == "sensor_fault"
                assert ev_rows[0].severity == "warning"

            # 3. Scenario: phase_loss -> PHASE_LOSS + imbalances + L3/L1/L2 thresholds
            _run_simulator_scenario(
                device_id="MG-DEV-002",
                profile_id="MG-MOTOR-002",
                scenario="phase_loss",
                duration_s=10.0,
                output_dir=tmp_path / "phase_loss",
                broker_host=broker_host,
                broker_port=broker_port,
                device_user=device_user,
                device_password=device_password,
            )
            _wait_for_telemetry_count(session_factory, "MG-DEV-002", 10)
            time.sleep(0.5)

            with session_factory() as session:
                ev_rows = session.scalars(
                    select(Event).where(Event.device_id == "MG-DEV-002")
                ).all()
                codes = {e.code for e in ev_rows}
                expected_pl_codes = {
                    "PHASE_LOSS",
                    "VOLTAGE_IMBALANCE",
                    "CURRENT_IMBALANCE",
                    "THRESHOLD_VOLTAGE_V_L3",
                    "THRESHOLD_CURRENT_A_L1",
                    "THRESHOLD_CURRENT_A_L2",
                }
                assert codes == expected_pl_codes
                assert all(e.category == "motor_fault" for e in ev_rows)
                assert all(e.severity == "critical" for e in ev_rows)

            # 4. Malformed message & unregistered device land in dead_letter, not telemetry
            with session_factory() as session:
                before_tel = session.scalar(select(func.count()).select_from(Telemetry)) or 0

            _publish_raw_mqtt(
                host=broker_host,
                port=broker_port,
                username=device_user,
                password=device_password,
                topic="motorguard/v1/MG-DEV-001/telemetry",
                payload="{not-valid-json",
            )
            dl_json = _wait_for_dead_letter_row(
                session_factory, reason_substring="invalid_json"
            )
            assert dl_json.device_id == "MG-DEV-001"

            unreg_payload = json.dumps(
                {
                    "schema_version": "1.0",
                    "device_id": "MG-DEV-998",
                    "motor_profile_id": "MG-MOTOR-001",
                    "timestamp": "2026-12-13T12:00:00Z",
                    "state": "running",
                    "firmware_version": "1.0.0",
                    "alarm_state": "normal",
                    "measurements": {
                        "temperature_c": {"value": 45.0, "unit": "C", "status": "ok"}
                    },
                }
            )
            _publish_raw_mqtt(
                host=broker_host,
                port=broker_port,
                username=device_user,
                password=device_password,
                topic="motorguard/v1/MG-DEV-998/telemetry",
                payload=unreg_payload,
            )
            dl_unreg = _wait_for_dead_letter_row(
                session_factory, reason_substring="unregistered_device"
            )
            assert dl_unreg.device_id == "MG-DEV-998"

            with session_factory() as session:
                after_tel = session.scalar(select(func.count()).select_from(Telemetry)) or 0
                assert after_tel == before_tel

            # 5. Duplicate (device_id, timestamp) idempotency + offline timeout system event
            dup_ts = datetime(2026, 12, 13, 13, 0, 0, tzinfo=UTC)
            dup_payload = json.dumps(
                {
                    "schema_version": "1.0",
                    "device_id": "MG-DEV-004",
                    "motor_profile_id": "MG-MOTOR-001",
                    "timestamp": dup_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "state": "running",
                    "firmware_version": "1.0.0",
                    "alarm_state": "normal",
                    "measurements": {
                        "temperature_c": {"value": 45.0, "unit": "C", "status": "ok"}
                    },
                }
            )
            _publish_raw_mqtt(
                host=broker_host,
                port=broker_port,
                username=device_user,
                password=device_password,
                topic="motorguard/v1/MG-DEV-004/telemetry",
                payload=dup_payload,
            )
            _publish_raw_mqtt(
                host=broker_host,
                port=broker_port,
                username=device_user,
                password=device_password,
                topic="motorguard/v1/MG-DEV-004/telemetry",
                payload=dup_payload,
            )
            _wait_for_telemetry_count(session_factory, "MG-DEV-004", 1)
            time.sleep(0.5)
            with session_factory() as session:
                dup_count = session.scalar(
                    select(func.count())
                    .select_from(Telemetry)
                    .where(Telemetry.device_id == "MG-DEV-004", Telemetry.ts == dup_ts)
                )
                assert dup_count == 1

            # Offline timeout system event check
            proc = IngestionProcessor(session_factory, offline_timeout_seconds=1.0)
            future_now = datetime.now(UTC) + timedelta(seconds=60)
            marked = proc.check_offline_devices(now=future_now)
            assert marked >= 1
            with session_factory() as session:
                offline_ev = session.scalar(
                    select(Event).where(
                        Event.device_id == "MG-DEV-004",
                        Event.code == "DEVICE_OFFLINE",
                        Event.cleared_at.is_(None),
                    )
                )
                assert offline_ev is not None
                assert offline_ev.category == "system"
                assert offline_ev.severity == "warning"
        finally:
            engine.dispose()
    finally:
        if started_compose and os.getenv("COMPOSE_KEEP_UP") != "1":
            _run_compose("down")
