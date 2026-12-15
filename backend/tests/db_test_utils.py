"""In-memory SQLite test harness compatible with PostgreSQL ORM models."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, MetaData, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.core.security import UserRole, hash_password
from app.db.base import Base
from app.db.models import Device, Event, MotorProfile, Telemetry, User, UserDevicePermission
from app.db.seed import seed_motor_profiles
from app.main import create_app


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: JSONB, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type: BigInteger, _compiler: Any, **_kw: Any) -> str:
    return "INTEGER"


def _create_sqlite_schema(engine: Engine) -> None:
    """Create all ORM tables on SQLite, adapting PostgreSQL regex CHECK syntax."""
    test_metadata = MetaData()
    for table in Base.metadata.tables.values():
        copied = table.to_metadata(test_metadata)
        copied.constraints = {
            c
            for c in copied.constraints
            if not (isinstance(c, CheckConstraint) and " ~ " in str(c.sqltext))
        }
    test_metadata.create_all(engine)


def create_test_db() -> tuple[Engine, sessionmaker[Session]]:
    """Create an isolated in-memory SQLite DB with FK enforcement and now() function."""
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: sqlite3.Connection, _record: Any) -> None:
        dbapi_conn.execute("PRAGMA foreign_keys=ON")
        dbapi_conn.create_function("now", 0, lambda: datetime.now(UTC).isoformat())
        dbapi_conn.create_function(
            "regexp",
            2,
            lambda pattern, value: bool(re.search(pattern, value or "")),
        )

    _create_sqlite_schema(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, factory


def make_test_settings(**overrides: Any) -> Settings:
    """Build deterministic Settings for API tests (no real secrets, MQTT disabled)."""
    defaults: dict[str, Any] = {
        "app_env": "test",
        "database_url": None,
        "mqtt_enabled": False,
        "jwt_secret_key": "test-jwt-secret-key-for-unit-tests-only-32bytes",
        "jwt_access_token_expire_minutes": 15,
        "jwt_refresh_token_expire_days": 7,
        "cors_origins": ["http://localhost:5173"],
        "login_rate_limit_attempts": 10,
        "login_rate_limit_window_seconds": 60,
        "telemetry_default_limit": 100,
        "telemetry_max_limit": 100,
        "sse_heartbeat_seconds": 1.0,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def build_test_app_and_db(**setting_overrides: Any) -> tuple[Any, Engine, sessionmaker[Session]]:
    """Build FastAPI app wired to an in-memory SQLite session factory."""
    engine, session_factory = create_test_db()
    settings = make_test_settings(**setting_overrides)
    application = create_app(settings=settings)
    application.state.session_factory = session_factory
    return application, engine, session_factory


def seed_api_fixtures(session: Session) -> dict[str, Any]:
    """Populate motor profiles, devices, telemetry, events, and test users."""
    seed_motor_profiles(session)

    dev1 = Device(
        device_id="MG-DEV-001",
        motor_profile_id="MG-MOTOR-001",
        name="Coolant Pump A",
        plant="Plant-1",
        line="Line-A",
        machine="Pump-1",
        firmware_version="1.0.0",
        status="online",
        alarm_state="warning",
        last_seen_at=datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC),
    )
    dev2 = Device(
        device_id="MG-DEV-002",
        motor_profile_id="MG-MOTOR-002",
        name="Main Compressor B",
        plant="Plant-2",
        line="Line-B",
        machine="Comp-2",
        firmware_version="1.0.0",
        status="online",
        alarm_state="normal",
        last_seen_at=datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC),
    )
    session.add_all([dev1, dev2])
    session.flush()

    tel1 = Telemetry(
        device_id="MG-DEV-001",
        ts=datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC),
        state="running",
        alarm_state="normal",
        measurements={
            "temperature_c": {"value": 55.0, "unit": "C", "status": "ok"},
            "rpm": {"value": 1440.0, "unit": "rpm", "status": "ok"},
        },
    )
    tel2 = Telemetry(
        device_id="MG-DEV-001",
        ts=datetime(2026, 12, 13, 10, 0, 30, tzinfo=UTC),
        state="running",
        alarm_state="warning",
        measurements={
            "temperature_c": {"value": 72.0, "unit": "C", "status": "ok"},
            "rpm": {"value": 1435.0, "unit": "rpm", "status": "ok"},
        },
    )
    tel3 = Telemetry(
        device_id="MG-DEV-001",
        ts=datetime(2026, 12, 13, 10, 1, 10, tzinfo=UTC),
        state="running",
        alarm_state="warning",
        measurements={
            "temperature_c": {"value": 74.0, "unit": "C", "status": "ok"},
            "rpm": {"value": 1430.0, "unit": "rpm", "status": "ok"},
        },
    )
    tel4 = Telemetry(
        device_id="MG-DEV-002",
        ts=datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC),
        state="running",
        alarm_state="normal",
        measurements={
            "temperature_c": {"value": 45.0, "unit": "C", "status": "ok"},
        },
    )
    session.add_all([tel1, tel2, tel3, tel4])

    ev1 = Event(
        device_id="MG-DEV-001",
        ts=datetime(2026, 12, 13, 10, 0, 30, tzinfo=UTC),
        category="motor_fault",
        severity="warning",
        code="OVER_TEMP_WARN",
        message="Winding temperature exceeded warning threshold",
        details={"temperature_c": 72.0},
    )
    ev2 = Event(
        device_id="MG-DEV-002",
        ts=datetime(2026, 12, 13, 9, 50, 0, tzinfo=UTC),
        category="sensor_fault",
        severity="critical",
        code="SENSOR_FAULT_RPM",
        message="RPM sensor fault",
        details={"channel": "rpm"},
        cleared_at=datetime(2026, 12, 13, 9, 55, 0, tzinfo=UTC),
    )
    session.add_all([ev1, ev2])
    session.flush()

    admin = User(
        username="admin_user",
        password_hash=hash_password("AdminPass123!"),
        role=UserRole.ADMIN.value,
        is_active=True,
        all_devices_access=True,
    )
    engineer = User(
        username="engineer_user",
        password_hash=hash_password("EngineerPass123!"),
        role=UserRole.ENGINEER.value,
        is_active=True,
        all_devices_access=True,
    )
    operator = User(
        username="operator_user",
        password_hash=hash_password("OperatorPass123!"),
        role=UserRole.OPERATOR.value,
        is_active=True,
        all_devices_access=True,
    )
    restricted_op = User(
        username="restricted_operator",
        password_hash=hash_password("RestrictedPass123!"),
        role=UserRole.OPERATOR.value,
        is_active=True,
        all_devices_access=False,
    )
    session.add_all([admin, engineer, operator, restricted_op])
    session.flush()

    session.add(UserDevicePermission(user_id=restricted_op.id, device_id="MG-DEV-001"))
    session.commit()

    profile1 = session.get(MotorProfile, "MG-MOTOR-001")
    assert profile1 is not None
    return {
        "admin": admin,
        "engineer": engineer,
        "operator": operator,
        "restricted_operator": restricted_op,
        "ev1": ev1,
        "ev2": ev2,
        "profile1": profile1,
    }

