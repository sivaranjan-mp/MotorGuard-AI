"""Deterministic unit tests for FastAPI /health, ORM metadata, and seed profiles."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql

from app import main as app_main
from app.db import models as _models  # noqa: F401
from app.db.base import Base
from app.db.seed import DEMO_THRESHOLD_NOTE, build_demo_motor_profiles


@pytest.fixture()
def client() -> Iterator[TestClient]:
    """Provide FastAPI TestClient."""
    with TestClient(app_main.app) as test_client:
        yield test_client


def test_health_returns_200_when_database_ok(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health returns 200 and advisory_only=true when DB probe succeeds."""
    monkeypatch.setattr(app_main, "check_database_health", lambda: (True, "ok"))

    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok", "advisory_only": True}


def test_health_returns_503_when_database_unavailable(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /health returns 503 without leaking connection details when DB fails."""
    monkeypatch.setattr(
        app_main,
        "check_database_health",
        lambda: (False, "connection refused"),
    )

    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {
        "status": "degraded",
        "database": "unavailable",
        "advisory_only": True,
    }


def test_orm_tables_constraints_and_indexes_match_specification() -> None:
    """Verify exact table names, JSONB, CHECKs, FKs, UNIQUE, and DESC indexes."""
    expected_tables = {
        "motor_profiles",
        "devices",
        "telemetry",
        "events",
        "users",
        "user_device_permissions",
        "refresh_tokens",
        "audit_log",
        "dead_letter",
    }
    assert set(Base.metadata.tables.keys()) == expected_tables

    # No native PostgreSQL ENUM types
    for table in Base.metadata.tables.values():
        for column in table.columns:
            assert not isinstance(column.type, postgresql.ENUM)

    # motor_profiles checks & JSONB
    mp_table = Base.metadata.tables["motor_profiles"]
    assert isinstance(mp_table.c.thresholds.type, postgresql.JSONB)
    mp_checks = {
        c.name for c in mp_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_motor_profiles_id_format" in mp_checks
    assert "ck_motor_profiles_motor_type" in mp_checks

    # devices FK & status/alarm_state checks
    dev_table = Base.metadata.tables["devices"]
    dev_fks = list(dev_table.foreign_keys)
    assert len(dev_fks) == 1
    assert dev_fks[0].column.table.name == "motor_profiles"
    assert dev_fks[0].ondelete == "RESTRICT"
    assert dev_table.c.motor_profile_id.nullable is False
    dev_checks = {
        c.name for c in dev_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_devices_status" in dev_checks
    assert "ck_devices_alarm_state" in dev_checks

    # telemetry UNIQUE (device_id, ts) and DESC index
    tel_table = Base.metadata.tables["telemetry"]
    assert isinstance(tel_table.c.measurements.type, postgresql.JSONB)
    tel_uqs = [
        c for c in tel_table.constraints if isinstance(c, UniqueConstraint)
    ]
    assert any(
        c.name == "uq_telemetry_device_ts"
        and [col.name for col in c.columns] == ["device_id", "ts"]
        for c in tel_uqs
    )
    tel_indexes = {idx.name: idx for idx in tel_table.indexes}
    assert "ix_telemetry_device_id_ts_desc" in tel_indexes

    # events ON DELETE RESTRICT FKs and DESC index
    ev_table = Base.metadata.tables["events"]
    assert isinstance(ev_table.c.details.type, postgresql.JSONB)
    ev_fks = {fk.parent.name: fk for fk in ev_table.foreign_keys}
    assert ev_fks["acknowledged_by"].ondelete == "RESTRICT"
    assert ev_fks["reset_by"].ondelete == "RESTRICT"
    assert ev_table.c.acknowledged_by.nullable is True
    assert ev_table.c.reset_by.nullable is True
    ev_indexes = {idx.name: idx for idx in ev_table.indexes}
    assert "ix_events_device_id_ts_desc" in ev_indexes
    assert "uq_events_open_device_code" in ev_indexes
    assert ev_table.c.cleared_at.nullable is True

    # users unique username & role check
    user_table = Base.metadata.tables["users"]
    assert user_table.c.username.unique is True
    assert user_table.c.all_devices_access.nullable is False
    user_checks = {
        c.name for c in user_table.constraints if isinstance(c, CheckConstraint)
    }
    assert "ck_users_role" in user_checks

    # user_device_permissions & refresh_tokens
    udp_table = Base.metadata.tables["user_device_permissions"]
    udp_fks = {fk.parent.name: fk for fk in udp_table.foreign_keys}
    assert udp_fks["user_id"].ondelete == "CASCADE"
    assert udp_fks["device_id"].ondelete == "CASCADE"

    rt_table = Base.metadata.tables["refresh_tokens"]
    assert rt_table.c.jti.unique is True
    rt_indexes = {idx.name: idx for idx in rt_table.indexes}
    assert "ix_refresh_tokens_user_id" in rt_indexes

    # audit_log nullable user_id
    audit_table = Base.metadata.tables["audit_log"]
    assert audit_table.c.user_id.nullable is True
    assert isinstance(audit_table.c.details.type, postgresql.JSONB)

    # dead_letter table
    dl_table = Base.metadata.tables["dead_letter"]
    dl_indexes = {idx.name: idx for idx in dl_table.indexes}
    assert "ix_dead_letter_received_at_desc" in dl_indexes


def test_demo_seed_profiles_have_placeholder_labels() -> None:
    """Seed builder provides single-phase and three-phase demo profiles clearly labelled."""
    profiles = build_demo_motor_profiles()
    assert len(profiles) == 2
    by_type = {p["motor_type"]: p for p in profiles}
    assert set(by_type.keys()) == {"single_phase", "three_phase"}

    for profile in profiles:
        thresholds = profile["thresholds"]
        assert thresholds["label"] == DEMO_THRESHOLD_NOTE
        for key, entry in thresholds.items():
            if key == "label":
                continue
            assert entry["label"] == DEMO_THRESHOLD_NOTE
