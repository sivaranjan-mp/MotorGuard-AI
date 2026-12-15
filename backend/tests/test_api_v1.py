"""Comprehensive REST API v1 tests: auth, endpoints, 401/403/422, role matrix, audit log."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.security import create_access_token, verify_password
from app.db.models import AuditLog, RefreshToken, User
from tests.db_test_utils import (
    build_test_app_and_db,
    make_test_settings,
    seed_api_fixtures,
)


@pytest.fixture()
def api_env() -> Iterator[tuple[TestClient, sessionmaker[Session], dict[str, Any]]]:
    """Provide TestClient, session_factory, and seeded fixtures."""
    application, engine, session_factory = build_test_app_and_db(
        login_rate_limit_attempts=20,
        telemetry_default_limit=20,
        telemetry_max_limit=50,
    )
    with session_factory() as session:
        fixtures = seed_api_fixtures(session)
    with TestClient(application) as client:
        yield client, session_factory, fixtures
    engine.dispose()


def _login(client: TestClient, username: str, password: str) -> dict[str, Any]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _assert_error_shape(resp: Any, expected_status: int, expected_code: str | None = None) -> None:
    assert resp.status_code == expected_status, resp.text
    body = resp.json()
    assert "error" in body
    assert isinstance(body["error"]["code"], str)
    assert isinstance(body["error"]["message"], str)
    if expected_code is not None:
        assert body["error"]["code"] == expected_code


def test_auth_login_refresh_logout_me_and_audit(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, session_factory, _fx = api_env

    # 422 on malformed login payload
    _assert_error_shape(
        client.post("/api/v1/auth/login", json={"username": ""}),
        422,
        "validation_error",
    )

    # 401 on bad credentials -> writes audit_log
    _assert_error_shape(
        client.post(
            "/api/v1/auth/login",
            json={"username": "admin_user", "password": "WrongPassword!"},
        ),
        401,
        "invalid_credentials",
    )

    # Success login -> argon2 verified, JWT issued
    tokens = _login(client, "admin_user", "AdminPass123!")
    assert tokens["token_type"] == "bearer"
    assert tokens["expires_in"] == 900
    assert tokens["user"]["username"] == "admin_user"
    assert "password_hash" not in tokens["user"]

    # /auth/me success & 401
    _assert_error_shape(client.get("/api/v1/auth/me"), 401, "missing_credentials")
    me_resp = client.get("/api/v1/auth/me", headers=_auth_header(tokens["access_token"]))
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == "admin"

    # Refresh token rejects access token (401) and missing field (422)
    _assert_error_shape(
        client.post("/api/v1/auth/refresh", json={}),
        422,
        "validation_error",
    )
    _assert_error_shape(
        client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["access_token"]}),
        401,
        "invalid_token_type",
    )

    # Refresh succeeds & rotates old refresh token
    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert refreshed.status_code == 200
    new_tokens = refreshed.json()
    assert new_tokens["refresh_token"] != tokens["refresh_token"]

    # Reusing rotated refresh token fails with 401
    _assert_error_shape(
        client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}),
        401,
        "invalid_refresh_token",
    )

    # Logout revokes new refresh token
    _assert_error_shape(client.post("/api/v1/auth/logout"), 401)
    logout_resp = client.post(
        "/api/v1/auth/logout",
        headers=_auth_header(new_tokens["access_token"]),
        json={"refresh_token": new_tokens["refresh_token"]},
    )
    assert logout_resp.status_code == 200
    _assert_error_shape(
        client.post("/api/v1/auth/refresh", json={"refresh_token": new_tokens["refresh_token"]}),
        401,
        "invalid_refresh_token",
    )

    # Expired access token returns 401
    expired_settings = make_test_settings()
    expired_token, _ = create_access_token(
        user_id=tokens["user"]["id"],
        username="admin_user",
        role="admin",
        settings=expired_settings,
        now=datetime.now(UTC) - timedelta(hours=1),
    )
    _assert_error_shape(
        client.get("/api/v1/auth/me", headers=_auth_header(expired_token)),
        401,
        "token_expired",
    )

    with session_factory() as session:
        actions = list(session.scalars(select(AuditLog.action).order_by(AuditLog.id)).all())
        assert "auth.login_failed" in actions
        assert "auth.login_success" in actions
        assert "auth.token_refreshed" in actions
        assert "auth.logout" in actions


def test_login_rate_limiting_enforced() -> None:
    application, engine, session_factory = build_test_app_and_db(
        login_rate_limit_attempts=3,
        login_rate_limit_window_seconds=60,
    )
    try:
        with session_factory() as session:
            seed_api_fixtures(session)
        with TestClient(application) as client:
            for _ in range(3):
                resp = client.post(
                    "/api/v1/auth/login",
                    json={"username": "admin_user", "password": "wrong"},
                )
                assert resp.status_code == 401

            blocked = client.post(
                "/api/v1/auth/login",
                json={"username": "admin_user", "password": "AdminPass123!"},
            )
            _assert_error_shape(blocked, 429, "rate_limit_exceeded")
            assert "Retry-After" in blocked.headers
    finally:
        engine.dispose()


def test_motors_and_telemetry_endpoints_with_permissions_and_downsample(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, _sf, _fx = api_env
    op_tok = _login(client, "operator_user", "OperatorPass123!")["access_token"]
    rest_tok = _login(client, "restricted_operator", "RestrictedPass123!")["access_token"]

    # 401 unauthenticated
    _assert_error_shape(client.get("/api/v1/motors"), 401)
    _assert_error_shape(client.get("/api/v1/motors/MG-DEV-001"), 401)
    _assert_error_shape(client.get("/api/v1/motors/MG-DEV-001/telemetry"), 401)

    # 422 invalid query / path params
    _assert_error_shape(
        client.get("/api/v1/motors?status=bogus", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.get("/api/v1/motors/BAD-ID", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.get("/api/v1/motors/BAD-ID/telemetry", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.get("/api/v1/motors/MG-DEV-001/telemetry?limit=51", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.get(
            "/api/v1/motors/MG-DEV-001/telemetry?downsample=2h",
            headers=_auth_header(op_tok),
        ),
        422,
    )
    _assert_error_shape(
        client.get(
            "/api/v1/motors/MG-DEV-001/telemetry?from=2026-12-13T11:00:00Z&to=2026-12-13T10:00:00Z",
            headers=_auth_header(op_tok),
        ),
        422,
    )

    # Unrestricted operator sees both motors + latest telemetry
    motors_resp = client.get("/api/v1/motors", headers=_auth_header(op_tok))
    assert motors_resp.status_code == 200
    motors = motors_resp.json()
    assert [m["device_id"] for m in motors] == ["MG-DEV-001", "MG-DEV-002"]
    assert motors[0]["open_events_count"] == 1
    assert motors[0]["latest_telemetry"]["measurements"]["temperature_c"]["value"] == 74.0

    # Restricted operator sees only MG-DEV-001 and gets 403 on MG-DEV-002
    rest_motors = client.get("/api/v1/motors", headers=_auth_header(rest_tok)).json()
    assert [m["device_id"] for m in rest_motors] == ["MG-DEV-001"]
    _assert_error_shape(
        client.get("/api/v1/motors/MG-DEV-002", headers=_auth_header(rest_tok)),
        403,
        "device_access_denied",
    )
    _assert_error_shape(
        client.get("/api/v1/motors/MG-DEV-002/telemetry", headers=_auth_header(rest_tok)),
        403,
        "device_access_denied",
    )

    # Motor detail success and 404
    detail = client.get("/api/v1/motors/MG-DEV-001", headers=_auth_header(rest_tok))
    assert detail.status_code == 200
    assert detail.json()["motor_profile"]["id"] == "MG-MOTOR-001"
    _assert_error_shape(
        client.get("/api/v1/motors/MG-DEV-999", headers=_auth_header(op_tok)),
        404,
    )

    # Telemetry pagination
    page1 = client.get(
        "/api/v1/motors/MG-DEV-001/telemetry?limit=2&offset=0&order=asc",
        headers=_auth_header(op_tok),
    )
    assert page1.status_code == 200
    p1_data = page1.json()
    assert p1_data["total"] == 3
    assert len(p1_data["items"]) == 2
    assert p1_data["has_more"] is True

    # Telemetry downsampling (1m buckets: 10:00 has 55.0 and 72.0 -> avg 63.5; 10:01 has 74.0)
    ds_resp = client.get(
        "/api/v1/motors/MG-DEV-001/telemetry?downsample=1m&order=asc",
        headers=_auth_header(op_tok),
    )
    assert ds_resp.status_code == 200
    ds_items = ds_resp.json()["items"]
    assert len(ds_items) == 2
    assert ds_items[0]["sample_count"] == 2
    assert ds_items[0]["measurements"]["temperature_c"]["value"] == 63.5
    assert ds_items[0]["alarm_state"] == "warning"
    assert ds_items[1]["sample_count"] == 1


def test_events_acknowledge_reset_record_and_audit(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, session_factory, fx = api_env
    op_tok = _login(client, "operator_user", "OperatorPass123!")["access_token"]
    eng_tok = _login(client, "engineer_user", "EngineerPass123!")["access_token"]
    rest_tok = _login(client, "restricted_operator", "RestrictedPass123!")["access_token"]
    ev1_id = fx["ev1"].id
    ev2_id = fx["ev2"].id

    # 401
    _assert_error_shape(client.get("/api/v1/events"), 401)
    _assert_error_shape(client.post(f"/api/v1/events/{ev1_id}/acknowledge"), 401)
    _assert_error_shape(client.post(f"/api/v1/events/{ev1_id}/reset-record"), 401)

    # 422 invalid filters & path ids
    _assert_error_shape(
        client.get("/api/v1/events?category=bad", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.post("/api/v1/events/0/acknowledge", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.post(
            f"/api/v1/events/{ev1_id}/reset-record",
            headers=_auth_header(eng_tok),
            json={"unexpected": 1},
        ),
        422,
    )

    # Filtering & device permission
    open_events = client.get("/api/v1/events?open_only=true", headers=_auth_header(op_tok)).json()
    assert open_events["total"] == 1
    assert open_events["items"][0]["id"] == ev1_id

    rest_events = client.get("/api/v1/events", headers=_auth_header(rest_tok)).json()
    assert [e["device_id"] for e in rest_events["items"]] == ["MG-DEV-001"]
    _assert_error_shape(
        client.get("/api/v1/events?device_id=MG-DEV-002", headers=_auth_header(rest_tok)),
        403,
    )
    _assert_error_shape(
        client.post(f"/api/v1/events/{ev2_id}/acknowledge", headers=_auth_header(rest_tok)),
        403,
    )

    # Operator CAN acknowledge, CANNOT reset-record (403)
    ack_resp = client.post(
        f"/api/v1/events/{ev1_id}/acknowledge",
        headers=_auth_header(op_tok),
        json={"note": "Dispatched technician"},
    )
    assert ack_resp.status_code == 200
    assert ack_resp.json()["acknowledged_by"] == fx["operator"].id
    assert ack_resp.json()["details"]["acknowledge_note"] == "Dispatched technician"

    # Duplicate acknowledge returns 409
    _assert_error_shape(
        client.post(f"/api/v1/events/{ev1_id}/acknowledge", headers=_auth_header(op_tok)),
        409,
        "already_acknowledged",
    )

    # Operator gets 403 on reset-record
    _assert_error_shape(
        client.post(f"/api/v1/events/{ev1_id}/reset-record", headers=_auth_header(op_tok)),
        403,
        "insufficient_permissions",
    )

    # Engineer succeeds on reset-record
    reset_resp = client.post(
        f"/api/v1/events/{ev1_id}/reset-record",
        headers=_auth_header(eng_tok),
        json={"note": "Field trip relay manually reset after inspection"},
    )
    assert reset_resp.status_code == 200
    assert reset_resp.json()["reset_by"] == fx["engineer"].id
    assert reset_resp.json()["reset_at"] is not None

    with session_factory() as session:
        logs = list(
            session.scalars(
                select(AuditLog).where(AuditLog.target == f"event:{ev1_id}").order_by(AuditLog.id)
            ).all()
        )
        assert [log.action for log in logs] == ["event.acknowledge", "event.reset_record"]
        assert logs[1].details["hardware_control"] is False


def test_profiles_thresholds_validation_and_rbac(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, session_factory, _fx = api_env
    op_tok = _login(client, "operator_user", "OperatorPass123!")["access_token"]
    eng_tok = _login(client, "engineer_user", "EngineerPass123!")["access_token"]

    # 401
    _assert_error_shape(client.get("/api/v1/profiles/MG-MOTOR-001"), 401)
    _assert_error_shape(client.put("/api/v1/profiles/MG-MOTOR-001", json={}), 401)

    # 403 for operator on PUT, 200 on GET
    assert (
        client.get("/api/v1/profiles/MG-MOTOR-001", headers=_auth_header(op_tok)).status_code == 200
    )
    _assert_error_shape(
        client.put(
            "/api/v1/profiles/MG-MOTOR-001",
            headers=_auth_header(op_tok),
            json={"duty_class": "S2"},
        ),
        403,
    )

    # 422 validation errors: invalid ID, warn >= critical, warn_min <= critical_min, unit mismatch
    _assert_error_shape(
        client.get("/api/v1/profiles/BAD", headers=_auth_header(eng_tok)),
        422,
    )
    _assert_error_shape(
        client.put(
            "/api/v1/profiles/MG-MOTOR-001",
            headers=_auth_header(eng_tok),
            json={},
        ),
        422,
    )
    _assert_error_shape(
        client.put(
            "/api/v1/profiles/MG-MOTOR-001",
            headers=_auth_header(eng_tok),
            json={
                "thresholds": {
                    "temperature_c": {
                        "unit": "C",
                        "warn_max": 90.0,
                        "critical_max": 85.0,
                    }
                }
            },
        ),
        422,
    )
    _assert_error_shape(
        client.put(
            "/api/v1/profiles/MG-MOTOR-001",
            headers=_auth_header(eng_tok),
            json={
                "thresholds": {
                    "rpm": {
                        "unit": "rpm",
                        "critical_min": 1300.0,
                        "warn_min": 1300.0,
                        "warn_max": 1500.0,
                        "critical_max": 1550.0,
                    }
                }
            },
        ),
        422,
    )
    _assert_error_shape(
        client.put(
            "/api/v1/profiles/MG-MOTOR-001",
            headers=_auth_header(eng_tok),
            json={
                "thresholds": {
                    "temperature_c": {
                        "unit": "V",
                        "warn_max": 70.0,
                        "critical_max": 85.0,
                    }
                }
            },
        ),
        422,
    )

    # Valid update
    update_resp = client.put(
        "/api/v1/profiles/MG-MOTOR-001",
        headers=_auth_header(eng_tok),
        json={
            "thresholds": {
                "temperature_c": {
                    "unit": "C",
                    "warn_max": 72.0,
                    "critical_max": 88.0,
                }
            },
            "thresholds_label": "COMMISSIONED VALUE",
        },
    )
    assert update_resp.status_code == 200
    body = update_resp.json()
    assert body["thresholds"]["temperature_c"]["warn_max"] == 72.0
    assert body["thresholds"]["label"] == "COMMISSIONED VALUE"

    with session_factory() as session:
        audit = session.scalar(
            select(AuditLog).where(
                AuditLog.action == "profile.update",
                AuditLog.target == "profile:MG-MOTOR-001",
            )
        )
        assert audit is not None


def test_reports_csv_export(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, _sf, _fx = api_env
    op_tok = _login(client, "operator_user", "OperatorPass123!")["access_token"]
    rest_tok = _login(client, "restricted_operator", "RestrictedPass123!")["access_token"]

    _assert_error_shape(client.get("/api/v1/reports/motors/MG-DEV-001.csv"), 401)
    _assert_error_shape(
        client.get("/api/v1/reports/motors/MG-DEV-002.csv", headers=_auth_header(rest_tok)),
        403,
    )
    _assert_error_shape(
        client.get("/api/v1/reports/motors/INVALID.csv", headers=_auth_header(op_tok)),
        422,
    )
    _assert_error_shape(
        client.get(
            "/api/v1/reports/motors/MG-DEV-001.csv?from=2026-12-13T12:00:00Z&to=2026-12-13T10:00:00Z",
            headers=_auth_header(op_tok),
        ),
        422,
    )

    resp = client.get(
        "/api/v1/reports/motors/MG-DEV-001.csv",
        headers=_auth_header(rest_tok),
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "MG-DEV-001-telemetry.csv" in resp.headers["content-disposition"]

    rows = list(csv.DictReader(io.StringIO(resp.text)))
    assert len(rows) == 3
    assert rows[0]["device_id"] == "MG-DEV-001"
    assert rows[0]["temperature_c"] == "74.0"


def test_user_management_admin_only_and_audit_logs(
    api_env: tuple[TestClient, sessionmaker[Session], dict[str, Any]],
) -> None:
    client, session_factory, _fx = api_env
    admin_tok = _login(client, "admin_user", "AdminPass123!")["access_token"]
    eng_tok = _login(client, "engineer_user", "EngineerPass123!")["access_token"]
    op_tok = _login(client, "operator_user", "OperatorPass123!")["access_token"]

    # 401 & 403
    _assert_error_shape(client.get("/api/v1/users"), 401)
    _assert_error_shape(client.get("/api/v1/users", headers=_auth_header(eng_tok)), 403)
    _assert_error_shape(client.get("/api/v1/users", headers=_auth_header(op_tok)), 403)
    _assert_error_shape(client.get("/api/v1/audit-logs", headers=_auth_header(eng_tok)), 403)

    # 422 invalid user payload
    _assert_error_shape(
        client.post(
            "/api/v1/users",
            headers=_auth_header(admin_tok),
            json={
                "username": "ab",
                "password": "short",
                "role": "superadmin",
            },
        ),
        422,
    )
    _assert_error_shape(
        client.post(
            "/api/v1/users",
            headers=_auth_header(admin_tok),
            json={
                "username": "new_op",
                "password": "StrongPassword123!",
                "role": "operator",
                "permitted_device_ids": ["MG-DEV-999"],
            },
        ),
        422,
        "unknown_devices",
    )

    # Create user
    create_resp = client.post(
        "/api/v1/users",
        headers=_auth_header(admin_tok),
        json={
            "username": "plant1_op",
            "password": "Plant1Password!",
            "role": "operator",
            "permitted_device_ids": ["MG-DEV-001"],
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["username"] == "plant1_op"
    assert created["all_devices_access"] is False
    assert created["permitted_device_ids"] == ["MG-DEV-001"]
    assert "password_hash" not in created

    # Verify argon2 hash in DB and login works
    with session_factory() as session:
        db_user = session.scalar(select(User).where(User.username == "plant1_op"))
        assert db_user is not None
        assert db_user.password_hash.startswith("$argon2")
        assert verify_password("Plant1Password!", db_user.password_hash)

    new_user_tokens = _login(client, "plant1_op", "Plant1Password!")

    # Duplicate username -> 409
    _assert_error_shape(
        client.post(
            "/api/v1/users",
            headers=_auth_header(admin_tok),
            json={
                "username": "plant1_op",
                "password": "AnotherPassword123!",
                "role": "operator",
            },
        ),
        409,
        "username_exists",
    )

    # Deactivate user -> revokes refresh tokens and blocks access
    patch_resp = client.patch(
        f"/api/v1/users/{created['id']}",
        headers=_auth_header(admin_tok),
        json={"is_active": False},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_active"] is False

    _assert_error_shape(
        client.get("/api/v1/auth/me", headers=_auth_header(new_user_tokens["access_token"])),
        401,
        "inactive_user",
    )
    _assert_error_shape(
        client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": new_user_tokens["refresh_token"]},
        ),
        401,
        "invalid_refresh_token",
    )

    with session_factory() as session:
        rt = session.scalar(select(RefreshToken).where(RefreshToken.user_id == created["id"]))
        assert rt is not None and rt.revoked_at is not None

    # Admin audit logs query succeeds
    audit_resp = client.get(
        "/api/v1/audit-logs?action=user.create",
        headers=_auth_header(admin_tok),
    )
    assert audit_resp.status_code == 200
    assert audit_resp.json()["total"] >= 1


@pytest.mark.parametrize(
    ("method", "path", "payload", "expected_by_role"),
    [
        (
            "GET",
            "/api/v1/motors",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "GET",
            "/api/v1/motors/MG-DEV-001",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "GET",
            "/api/v1/motors/MG-DEV-001/telemetry",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "GET",
            "/api/v1/events",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "POST",
            "/api/v1/events/1/acknowledge",
            {},
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "POST",
            "/api/v1/events/1/reset-record",
            {},
            {"admin": 200, "engineer": 200, "operator": 403},
        ),
        (
            "GET",
            "/api/v1/profiles/MG-MOTOR-001",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "PUT",
            "/api/v1/profiles/MG-MOTOR-001",
            {"duty_class": "S1"},
            {"admin": 200, "engineer": 200, "operator": 403},
        ),
        (
            "GET",
            "/api/v1/reports/motors/MG-DEV-001.csv",
            None,
            {"admin": 200, "engineer": 200, "operator": 200},
        ),
        (
            "GET",
            "/api/v1/users",
            None,
            {"admin": 200, "engineer": 403, "operator": 403},
        ),
        (
            "POST",
            "/api/v1/users",
            {"username": "matrix_user", "password": "MatrixPassword123!", "role": "operator"},
            {"admin": 201, "engineer": 403, "operator": 403},
        ),
        (
            "GET",
            "/api/v1/audit-logs",
            None,
            {"admin": 200, "engineer": 403, "operator": 403},
        ),
    ],
)
def test_role_matrix(
    method: str,
    path: str,
    payload: dict[str, Any] | None,
    expected_by_role: dict[str, int],
) -> None:
    """Verify strict RBAC role matrix across admin, engineer, and operator."""
    credentials = {
        "admin": ("admin_user", "AdminPass123!"),
        "engineer": ("engineer_user", "EngineerPass123!"),
        "operator": ("operator_user", "OperatorPass123!"),
    }

    for role, expected_status in expected_by_role.items():
        application, engine, session_factory = build_test_app_and_db(
            login_rate_limit_attempts=20,
        )
        try:
            with session_factory() as session:
                seed_api_fixtures(session)
            with TestClient(application) as client:
                uname, pw = credentials[role]
                token = _login(client, uname, pw)["access_token"]
                resp = client.request(
                    method,
                    path,
                    headers=_auth_header(token),
                    json=payload,
                )
                assert resp.status_code == expected_status, (
                    f"{role} {method} {path} -> {resp.status_code}: {resp.text}"
                )
        finally:
            engine.dispose()

