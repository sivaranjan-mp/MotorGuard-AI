"""Tests for SSE live updates, CLI bootstrap, CORS, OpenAPI, and no-command safety."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select

from app import cli as app_cli
from app.core.config import Settings
from app.core.security import verify_password
from app.db.models import AuditLog, User
from app.ingestion.processor import IngestionProcessor
from app.rules.config import RuleConfig
from tests.db_test_utils import (
    build_test_app_and_db,
    create_test_db,
    seed_api_fixtures,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


async def _read_sse_events(
    lines_iter: Any,
    *,
    count: int,
    timeout_s: float = 5.0,
) -> list[tuple[str, dict[str, Any]]]:
    collected: list[tuple[str, dict[str, Any]]] = []
    event_name: str | None = None
    data_lines: list[str] = []

    async def _consume() -> None:
        nonlocal event_name, data_lines
        async for raw_line in lines_iter:
            line = raw_line.rstrip("\r\n")
            if line == "":
                if event_name is not None and data_lines:
                    payload = json.loads("\n".join(data_lines))
                    collected.append((event_name, payload))
                    event_name = None
                    data_lines = []
                    if len(collected) >= count:
                        return
                event_name = None
                data_lines = []
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data_lines.append(line[len("data:") :].strip())

    await asyncio.wait_for(_consume(), timeout=timeout_s)
    return collected


@contextmanager
def _running_uvicorn_server(application: Any) -> Iterator[str]:
    """Run FastAPI app on an ephemeral localhost port for real HTTP/SSE streaming tests."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5.0
        while not server.started:
            if time.monotonic() >= deadline:
                raise RuntimeError("Uvicorn test server failed to start in time")
            time.sleep(0.02)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_sse_stream_receives_telemetry_and_event_after_ingestion_filtered_by_device() -> None:
    """SSE pushes live telemetry + new events after ingestion, strictly filtered by user devices."""
    application, engine, session_factory = build_test_app_and_db(sse_heartbeat_seconds=5.0)
    try:
        with session_factory() as session:
            seed_api_fixtures(session)

        processor = IngestionProcessor(
            session_factory,
            rule_config=RuleConfig(debounce_samples=1, clear_debounce_samples=1),
            live_broker=application.state.live_broker,
        )

        with _running_uvicorn_server(application) as base_url:
            async with httpx.AsyncClient(base_url=base_url) as client:
                # 401 without auth
                unauth = await client.get("/api/v1/stream")
                assert unauth.status_code == 401

                login_resp = await client.post(
                    "/api/v1/auth/login",
                    json={"username": "restricted_operator", "password": "RestrictedPass123!"},
                )
                assert login_resp.status_code == 200
                token = login_resp.json()["access_token"]
                headers = {"Authorization": f"Bearer {token}"}

                # 403 when filtering explicitly to an unpermitted device
                forbidden = await client.get("/api/v1/stream?device_id=MG-DEV-002", headers=headers)
                assert forbidden.status_code == 403

                # 422 on malformed device_id
                bad_id = await client.get("/api/v1/stream?device_id=INVALID", headers=headers)
                assert bad_id.status_code == 422

                async with client.stream("GET", "/api/v1/stream", headers=headers) as stream_resp:
                    assert stream_resp.status_code == 200
                    assert stream_resp.headers["content-type"].startswith("text/event-stream")

                    lines = stream_resp.aiter_lines()
                    initial = await _read_sse_events(lines, count=1)
                    assert initial[0][0] == "connected"
                    assert initial[0][1]["advisory_only"] is True

                    base_ts = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)

                    # Ingest for UNPERMITTED device MG-DEV-002 -> must NOT reach restricted_operator
                    dev2_payload = {
                        "schema_version": "1.0",
                        "device_id": "MG-DEV-002",
                        "motor_profile_id": "MG-MOTOR-002",
                        "timestamp": base_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "state": "running",
                        "firmware_version": "1.0.0",
                        "alarm_state": "normal",
                        "measurements": {
                            "temperature_c": {"value": 99.0, "unit": "C", "status": "ok"},
                        },
                    }
                    res2 = processor.process_message(
                        "motorguard/v1/MG-DEV-002/telemetry",
                        json.dumps(dev2_payload).encode("utf-8"),
                        now=base_ts,
                    )
                    assert res2.accepted is True

                    # Ingest critical overheating telemetry for PERMITTED device MG-DEV-001
                    dev1_ts = base_ts + timedelta(seconds=2)
                    dev1_payload = {
                        "schema_version": "1.0",
                        "device_id": "MG-DEV-001",
                        "motor_profile_id": "MG-MOTOR-001",
                        "timestamp": dev1_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "state": "running",
                        "firmware_version": "1.0.0",
                        "alarm_state": "normal",
                        "measurements": {
                            "temperature_c": {"value": 92.0, "unit": "C", "status": "ok"},
                            "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
                        },
                    }
                    res1 = processor.process_message(
                        "motorguard/v1/MG-DEV-001/telemetry",
                        json.dumps(dev1_payload).encode("utf-8"),
                        now=dev1_ts,
                    )
                    assert res1.accepted is True
                    assert res1.transitions_applied >= 1

                    received = await _read_sse_events(lines, count=2)
                    assert received[0][0] == "telemetry"
                    assert received[0][1]["device_id"] == "MG-DEV-001"
                    assert received[0][1]["measurements"]["temperature_c"]["value"] == 92.0

                    assert received[1][0] == "event"
                    assert received[1][1]["device_id"] == "MG-DEV-001"
                    assert received[1][1]["severity"] == "critical"
                    assert received[1][1]["code"] == "THRESHOLD_TEMPERATURE_C"
    finally:
        engine.dispose()


def test_cli_create_admin_requires_explicit_password_and_hashes_with_argon2() -> None:
    engine, session_factory = create_test_db()
    try:
        with session_factory() as session:
            user = app_cli.create_admin_user(
                session,
                username="bootstrap_admin",
                password="SuperSecureAdminPassword!",
            )
            assert user.role == "admin"
            assert user.password_hash.startswith("$argon2")
            assert verify_password("SuperSecureAdminPassword!", user.password_hash)

            # Duplicate username rejected
            with pytest.raises(ValueError, match="already exists"):
                app_cli.create_admin_user(
                    session,
                    username="bootstrap_admin",
                    password="AnotherPassword123!",
                )

            # Weak/short password rejected (never falls back to default)
            with pytest.raises(ValueError, match="at least 8"):
                app_cli.create_admin_user(
                    session,
                    username="other_admin",
                    password="123",
                )

            db_user = session.scalar(select(User).where(User.username == "bootstrap_admin"))
            assert db_user is not None
            audit = session.scalar(
                select(AuditLog).where(AuditLog.action == "user.bootstrap_admin")
            )
            assert audit is not None
    finally:
        engine.dispose()


def test_cors_from_env_and_no_wildcard_in_production() -> None:
    # Production rejects wildcard '*'
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(app_env="production", cors_origins=["*"])

    # Comma-separated env parsing works
    prod_settings = Settings(
        app_env="production",
        cors_origins="https://motorguard.example.com, https://ops.example.com",
    )
    assert prod_settings.cors_origins == [
        "https://motorguard.example.com",
        "https://ops.example.com",
    ]

    application, engine, _sf = build_test_app_and_db(
        cors_origins=["https://dashboard.example.com"]
    )
    try:
        with TestClient(application) as client:
            preflight = client.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": "https://dashboard.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert preflight.status_code == 200
            assert (
                preflight.headers.get("access-control-allow-origin")
                == "https://dashboard.example.com"
            )
    finally:
        engine.dispose()


def test_openapi_generated_and_no_device_command_routes_exist() -> None:
    """Verify OpenAPI schema, reset-record description, and absence of command routes."""
    application, engine, _sf = build_test_app_and_db()
    try:
        with TestClient(application) as client:
            resp = client.get("/openapi.json")
            assert resp.status_code == 200
            spec = resp.json()
            assert spec["openapi"].startswith("3.")
            assert spec["info"]["title"] == "MotorGuard AI Backend"

            reset_op = spec["paths"]["/api/v1/events/{event_id}/reset-record"]["post"]
            desc = reset_op["description"].lower()
            assert "does not control hardware" in desc
            assert "confirmed" in desc or "cleared" in desc

            # Prove exact allowlisted route paths and zero command/control routes
            expected_paths = {
                "/health",
                "/api/v1/health",
                "/api/v1/auth/login",
                "/api/v1/auth/refresh",
                "/api/v1/auth/logout",
                "/api/v1/auth/me",
                "/api/v1/motors",
                "/api/v1/motors/{device_id}",
                "/api/v1/motors/{device_id}/telemetry",
                "/api/v1/events",
                "/api/v1/events/{event_id}/acknowledge",
                "/api/v1/events/{event_id}/reset-record",
                "/api/v1/profiles",
                "/api/v1/profiles/{profile_id}",
                "/api/v1/reports/motors/{device_id}.csv",
                "/api/v1/stream",
                "/api/v1/users",
                "/api/v1/users/{user_id}",
                "/api/v1/audit-logs",
            }
            assert set(spec["paths"].keys()) == expected_paths

            forbidden_keywords = (
                "command",
                "control",
                "relay",
                "contactor",
                "actuate",
                "reboot",
                "restart",
                "mqtt/publish",
            )
            for route in application.routes:
                if not isinstance(route, APIRoute):
                    continue
                lower_path = route.path.lower()
                for kw in forbidden_keywords:
                    assert kw not in lower_path, f"Forbidden command keyword '{kw}' in {route.path}"
    finally:
        engine.dispose()

