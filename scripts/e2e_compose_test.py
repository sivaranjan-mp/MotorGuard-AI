"""End-to-end Docker Compose verification script for MotorGuard AI.

Runs the full Compose lifecycle:
1. `docker compose up -d --build --wait`
2. Database migrations (`alembic upgrade head`), profile seeding, device registration,
   and bootstrap admin user creation
3. Live simulator execution over MQTT for scenarios:
   `normal`, `overheating`, `sensor_disconnect`, `phase_loss`, `bearing_wear`
4. REST API login + assertions that expected events, health scores, and ML anomaly
   scores appear while no unexpected events appear
5. Clean teardown (`docker compose down -v --remove-orphans`)
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    """One simulated motor scenario and its API verification bounds."""

    scenario: str
    device_id: str
    motor_profile_id: str
    duration_s: float
    expected_codes_subset: frozenset[str]
    allowed_codes: frozenset[str]
    require_critical: bool = False
    forbid_categories: frozenset[str] = frozenset()
    require_missing_input: str | None = None
    min_health_score: float = 0.0
    max_health_score: float = 100.0
    min_peak_anomaly_score: float = 0.0
    max_peak_anomaly_score: float = 1.0


E2E_SCENARIO_SPECS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec(
        scenario="normal",
        device_id="MG-DEV-001",
        motor_profile_id="MG-MOTOR-001",
        duration_s=15.0,
        expected_codes_subset=frozenset(),
        allowed_codes=frozenset(),
        require_critical=False,
        forbid_categories=frozenset({"motor_fault", "sensor_fault", "system"}),
        min_health_score=80.0,
        max_health_score=100.0,
        min_peak_anomaly_score=0.0,
        max_peak_anomaly_score=0.4999,
    ),
    ScenarioSpec(
        scenario="overheating",
        device_id="MG-DEV-003",
        motor_profile_id="MG-MOTOR-001",
        duration_s=20.0,
        expected_codes_subset=frozenset({"THRESHOLD_TEMPERATURE_C", "TEMP_RISE_RATE_HIGH"}),
        allowed_codes=frozenset(
            {"THRESHOLD_TEMPERATURE_C", "TEMP_RISE_RATE_HIGH", "ANOMALY_SCORE_HIGH"}
        ),
        require_critical=True,
        forbid_categories=frozenset({"sensor_fault"}),
        min_health_score=0.0,
        max_health_score=90.0,
    ),
    ScenarioSpec(
        scenario="sensor_disconnect",
        device_id="MG-DEV-004",
        motor_profile_id="MG-MOTOR-001",
        duration_s=15.0,
        expected_codes_subset=frozenset({"SENSOR_FAULT_TEMPERATURE_C"}),
        allowed_codes=frozenset({"SENSOR_FAULT_TEMPERATURE_C", "ANOMALY_SCORE_HIGH"}),
        require_critical=False,
        forbid_categories=frozenset({"motor_fault"}),
        require_missing_input="temperature",
        min_health_score=0.0,
        max_health_score=100.0,
    ),
    ScenarioSpec(
        scenario="phase_loss",
        device_id="MG-DEV-002",
        motor_profile_id="MG-MOTOR-002",
        duration_s=12.0,
        expected_codes_subset=frozenset(
            {
                "PHASE_LOSS",
                "VOLTAGE_IMBALANCE",
                "CURRENT_IMBALANCE",
                "THRESHOLD_VOLTAGE_V_L3",
            }
        ),
        allowed_codes=frozenset(
            {
                "PHASE_LOSS",
                "VOLTAGE_IMBALANCE",
                "CURRENT_IMBALANCE",
                "THRESHOLD_VOLTAGE_V_L1",
                "THRESHOLD_VOLTAGE_V_L2",
                "THRESHOLD_VOLTAGE_V_L3",
                "THRESHOLD_CURRENT_A_L1",
                "THRESHOLD_CURRENT_A_L2",
                "THRESHOLD_CURRENT_A_L3",
                "THRESHOLD_TEMPERATURE_C",
                "TEMP_RISE_RATE_HIGH",
                "ANOMALY_SCORE_HIGH",
            }
        ),
        require_critical=True,
        forbid_categories=frozenset({"sensor_fault"}),
        min_health_score=0.0,
        max_health_score=85.0,
    ),
    ScenarioSpec(
        scenario="bearing_wear",
        device_id="MG-DEV-005",
        motor_profile_id="MG-MOTOR-001",
        duration_s=30.0,
        expected_codes_subset=frozenset({"ANOMALY_SCORE_HIGH", "THRESHOLD_VIBRATION_RMS_G"}),
        allowed_codes=frozenset(
            {
                "ANOMALY_SCORE_HIGH",
                "THRESHOLD_VIBRATION_RMS_G",
                "THRESHOLD_VIBRATION_PEAK_G",
                "THRESHOLD_VIBRATION_CREST_FACTOR",
                "THRESHOLD_VIBRATION_KURTOSIS",
                "TEMP_RISE_RATE_HIGH",
            }
        ),
        require_critical=False,
        forbid_categories=frozenset({"sensor_fault"}),
        min_health_score=0.0,
        max_health_score=95.0,
        min_peak_anomaly_score=0.5,
        max_peak_anomaly_score=1.0,
    ),
)


def assert_scenarios_via_api(
    client: Any,
    *,
    username: str,
    password: str,
    specs: tuple[ScenarioSpec, ...] = E2E_SCENARIO_SPECS,
) -> dict[str, dict[str, Any]]:
    """Authenticate via `/api/v1/auth/login` and verify events, health, and anomaly scores."""
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login_resp.status_code == 200, f"Login failed: {login_resp.text}"
    token = login_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    motors_resp = client.get("/api/v1/motors", headers=headers)
    assert motors_resp.status_code == 200, f"GET /motors failed: {motors_resp.text}"
    motor_ids = {m["device_id"] for m in motors_resp.json()}

    summary: dict[str, dict[str, Any]] = {}
    for spec in specs:
        assert spec.device_id in motor_ids, f"Missing motor '{spec.device_id}' in GET /motors"

        detail_resp = client.get(f"/api/v1/motors/{spec.device_id}", headers=headers)
        assert detail_resp.status_code == 200, detail_resp.text
        detail = detail_resp.json()

        health = detail["health_score"]
        assert health is not None, f"Missing health_score for {spec.device_id}"
        assert 0.0 <= float(health["score"]) <= 100.0
        assert spec.min_health_score <= float(health["score"]) <= spec.max_health_score, (
            f"{spec.scenario} ({spec.device_id}) health score {health['score']} "
            f"outside [{spec.min_health_score}, {spec.max_health_score}]"
        )
        assert 0.0 <= float(health["confidence"]) <= 1.0
        if spec.require_missing_input is not None:
            assert spec.require_missing_input in health["missing_inputs"], (
                f"Expected missing input '{spec.require_missing_input}' in {health['missing_inputs']}"
            )

        tel_resp = client.get(
            f"/api/v1/motors/{spec.device_id}/telemetry",
            params={"limit": 100, "order": "asc"},
            headers=headers,
        )
        assert tel_resp.status_code == 200, tel_resp.text
        tel_items = tel_resp.json()["items"]
        assert len(tel_items) >= 5, f"Expected telemetry rows for {spec.device_id}"

        anomaly_scores = [
            float(item["anomaly_score"])
            for item in tel_items
            if item.get("anomaly_score") is not None
        ]
        assert anomaly_scores, (
            f"Expected non-null anomaly_score values in telemetry for {spec.device_id}"
        )
        for score in anomaly_scores:
            assert 0.0 <= score <= 1.0
        peak_anomaly = max(anomaly_scores)
        assert spec.min_peak_anomaly_score <= peak_anomaly <= spec.max_peak_anomaly_score, (
            f"{spec.scenario} ({spec.device_id}) peak anomaly score {peak_anomaly} "
            f"outside [{spec.min_peak_anomaly_score}, {spec.max_peak_anomaly_score}]"
        )

        events_resp = client.get(
            "/api/v1/events",
            params={"device_id": spec.device_id, "limit": 200},
            headers=headers,
        )
        assert events_resp.status_code == 200, events_resp.text
        events = events_resp.json()["items"]
        codes = {ev["code"] for ev in events}

        missing_expected = spec.expected_codes_subset - codes
        assert not missing_expected, (
            f"{spec.scenario} ({spec.device_id}) missing expected event code(s): "
            f"{sorted(missing_expected)}; got {sorted(codes)}"
        )

        unexpected = codes - spec.allowed_codes
        assert not unexpected, (
            f"{spec.scenario} ({spec.device_id}) produced unexpected event code(s): "
            f"{sorted(unexpected)}"
        )

        for ev in events:
            assert ev["category"] not in spec.forbid_categories, (
                f"{spec.scenario} ({spec.device_id}) produced forbidden category "
                f"'{ev['category']}' ({ev['code']})"
            )
            if ev["code"] == "ANOMALY_SCORE_HIGH":
                assert ev["category"] == "motor_fault"
                assert ev["message"] == "possible abnormal pattern, inspection recommended"

        if spec.require_critical:
            assert any(ev["severity"] == "critical" for ev in events), (
                f"{spec.scenario} ({spec.device_id}) expected at least one critical event"
            )

        summary[spec.scenario] = {
            "device_id": spec.device_id,
            "telemetry_count": len(tel_items),
            "health_score": health["score"],
            "health_confidence": health["confidence"],
            "missing_inputs": health["missing_inputs"],
            "peak_anomaly_score": peak_anomaly,
            "event_codes": sorted(codes),
        }

    return summary


def _read_dotenv(dotenv_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not dotenv_path.is_file():
        return values
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _run_compose(docker_bin: str, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        [docker_bin, "compose", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command `docker compose {' '.join(args)}` failed (exit {proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def _wait_for_health(base_url: str, timeout_s: float = 90.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: str | None = None
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/health", timeout=2.0)
            if resp.status_code == 200 and resp.json().get("status") == "ok":
                return
        except (httpx.HTTPError, ValueError) as exc:
            last_err = str(exc)
        time.sleep(1.0)
    raise TimeoutError(
        f"Backend at {base_url}/health did not become healthy in {timeout_s}s ({last_err})"
    )


def _wait_until(predicate: Callable[[], bool], *, timeout_s: float = 20.0, desc: str) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for: {desc}")


def run_docker_compose_e2e(*, keep_up: bool = False) -> dict[str, dict[str, Any]]:
    """Run full Docker Compose E2E flow and return per-scenario verification summary."""
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        raise RuntimeError(
            "Docker CLI ('docker') is not installed or not on PATH. "
            "Install Docker Desktop/Engine to run the Compose E2E suite."
        )

    env_path = REPO_ROOT / ".env"
    created_temp_env = False
    if not env_path.exists():
        example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
        temp_pw = secrets.token_urlsafe(16)
        temp_jwt = secrets.token_urlsafe(32)
        rendered = (
            example.replace("REPLACE_WITH_LOCAL_DEV_POSTGRES_PASSWORD", temp_pw)
            .replace("REPLACE_WITH_LOCAL_DEV_MQTT_BACKEND_PASSWORD", temp_pw)
            .replace("REPLACE_WITH_LOCAL_DEV_MQTT_DEVICE_PASSWORD", temp_pw)
            .replace("REPLACE_WITH_LOCAL_DEV_JWT_SECRET_AT_LEAST_32_CHARS", temp_jwt)
        )
        env_path.write_text(rendered, encoding="utf-8")
        created_temp_env = True

    dotenv = {**_read_dotenv(env_path), **os.environ}
    backend_port = dotenv.get("BACKEND_PORT", "8000")
    base_url = f"http://127.0.0.1:{backend_port}"
    mqtt_host = "127.0.0.1"
    mqtt_port = int(dotenv.get("MQTT_BROKER_PORT", "1883"))
    mqtt_user = dotenv["MQTT_DEVICE_USER"]
    mqtt_password = dotenv["MQTT_DEVICE_PASSWORD"]

    admin_user = "e2e_admin"
    admin_password = f"E2eAdmin-{secrets.token_urlsafe(12)}!"

    try:
        _run_compose(docker_bin, "up", "-d", "--build", "--wait")
        _wait_for_health(base_url)

        _run_compose(docker_bin, "exec", "-T", "backend", "alembic", "upgrade", "head")
        _run_compose(docker_bin, "exec", "-T", "backend", "python", "-m", "app.db.seed")
        _run_compose(
            docker_bin,
            "exec",
            "-T",
            "-e",
            f"E2E_ADMIN_PASSWORD={admin_password}",
            "backend",
            "python",
            "-c",
            (
                "import os; from sqlalchemy import select; "
                "from app.cli import create_admin_user; "
                "from app.db.models import Device, User; "
                "from app.db.session import create_db_engine, create_session_factory; "
                "engine = create_db_engine(); sf = create_session_factory(engine); "
                "devices = ["
                "('MG-DEV-001','MG-MOTOR-001','Normal Bench Motor'),"
                "('MG-DEV-002','MG-MOTOR-002','Phase-Loss Bench Motor'),"
                "('MG-DEV-003','MG-MOTOR-001','Overheat Bench Motor'),"
                "('MG-DEV-004','MG-MOTOR-001','Sensor-Disconnect Motor'),"
                "('MG-DEV-005','MG-MOTOR-001','Bearing-Wear Motor')"
                "]; "
                "with sf() as s:\n"
                "    for did, mpid, nm in devices:\n"
                "        if s.get(Device, did) is None:\n"
                "            s.add(Device(device_id=did, motor_profile_id=mpid, name=nm, "
                "plant='E2E', line='L1', machine=did, firmware_version='1.0.0'))\n"
                "    if s.scalar(select(User).where(User.username == 'e2e_admin')) is None:\n"
                "        create_admin_user(s, username='e2e_admin', password=os.environ['E2E_ADMIN_PASSWORD'])\n"
                "    else:\n"
                "        s.commit()\n"
                "engine.dispose()"
            ),
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            for spec in E2E_SCENARIO_SPECS:
                cmd = [
                    sys.executable,
                    "-m",
                    "simulator",
                    "--device",
                    spec.device_id,
                    "--profile",
                    spec.motor_profile_id,
                    "--scenario",
                    spec.scenario,
                    "--rate-hz",
                    "1",
                    "--duration-s",
                    str(spec.duration_s),
                    "--seed",
                    "42",
                    "--start-time",
                    "now",
                    "--fast",
                    "--broker",
                    mqtt_host,
                    "--port",
                    str(mqtt_port),
                    "--username",
                    mqtt_user,
                    "--password",
                    mqtt_password,
                    "--output-dir",
                    str(tmp_path / spec.scenario),
                    "--quiet",
                ]
                proc = subprocess.run(
                    cmd,
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"Simulator failed for '{spec.scenario}':\n{proc.stdout}\n{proc.stderr}"
                    )

            with httpx.Client(base_url=base_url, timeout=10.0) as client:
                login_resp = client.post(
                    "/api/v1/auth/login",
                    json={"username": admin_user, "password": admin_password},
                )
                assert login_resp.status_code == 200, login_resp.text
                headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}
                for spec in E2E_SCENARIO_SPECS:
                    expected_min = round(spec.duration_s)

                    def _has_enough_samples(
                        did: str = spec.device_id,
                        needed: int = expected_min,
                    ) -> bool:
                        resp = client.get(
                            f"/api/v1/motors/{did}/telemetry",
                            params={"limit": 100},
                            headers=headers,
                        )
                        return int(resp.json()["total"]) >= needed

                    _wait_until(
                        _has_enough_samples,
                        timeout_s=20.0,
                        desc=f"{expected_min} telemetry samples for {spec.device_id}",
                    )

                return assert_scenarios_via_api(
                    client,
                    username=admin_user,
                    password=admin_password,
                )
    finally:
        if not keep_up:
            subprocess.run(
                [docker_bin, "compose", "down", "-v", "--remove-orphans"],
                cwd=REPO_ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
        if created_temp_env and env_path.exists():
            env_path.unlink()


def main() -> int:
    """CLI entrypoint for full Docker Compose E2E verification."""
    parser = argparse.ArgumentParser(description="MotorGuard AI Docker Compose E2E test runner.")
    parser.add_argument(
        "--keep-up",
        action="store_true",
        help="Do not tear down Docker Compose containers after completion.",
    )
    args = parser.parse_args()
    summary = run_docker_compose_e2e(keep_up=args.keep_up)
    for scenario, details in summary.items():
        print(f"[PASS] {scenario}: {details}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
