"""SQLAlchemy 2.x ORM models for MotorGuard AI."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class MotorProfile(Base):
    """Rated nameplate parameters and motor-specific advisory thresholds."""

    __tablename__ = "motor_profiles"
    __table_args__ = (
        CheckConstraint(
            "id ~ '^MG-MOTOR-[0-9]{3}$'",
            name="id_format",
        ),
        CheckConstraint(
            "motor_type IN ('single_phase', 'three_phase')",
            name="motor_type",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    motor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rated_voltage_v: Mapped[float] = mapped_column(Float, nullable=False)
    rated_current_a: Mapped[float] = mapped_column(Float, nullable=False)
    rated_frequency_hz: Mapped[float] = mapped_column(Float, nullable=False)
    rated_speed_rpm: Mapped[float] = mapped_column(Float, nullable=False)
    pole_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duty_class: Mapped[str] = mapped_column(String(32), nullable=False)
    thresholds: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    devices: Mapped[list[Device]] = relationship(back_populates="motor_profile")


class Device(Base):
    """Monitored edge device / simulator bound to a motor profile."""

    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(
            "device_id ~ '^MG-DEV-[0-9]{3}$'",
            name="device_id_format",
        ),
        CheckConstraint(
            "status IN ('online', 'offline', 'unknown')",
            name="status",
        ),
        CheckConstraint(
            "alarm_state IN ('normal', 'warning', 'critical')",
            name="alarm_state",
        ),
    )

    device_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    motor_profile_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("motor_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    plant: Mapped[str] = mapped_column(String(128), nullable=False)
    line: Mapped[str] = mapped_column(String(128), nullable=False)
    machine: Mapped[str] = mapped_column(String(128), nullable=False)
    firmware_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="unknown",
        server_default=text("'unknown'"),
    )
    alarm_state: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="normal",
        server_default=text("'normal'"),
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    motor_profile: Mapped[MotorProfile] = relationship(back_populates="devices")


class Telemetry(Base):
    """Time-series telemetry record ingested from MQTT."""

    __tablename__ = "telemetry"
    __table_args__ = (
        CheckConstraint(
            "state IN ('running', 'stopped', 'starting', 'tripped', 'unknown')",
            name="state",
        ),
        CheckConstraint(
            "alarm_state IN ('normal', 'warning', 'critical')",
            name="alarm_state",
        ),
        UniqueConstraint("device_id", "ts", name="uq_telemetry_device_ts"),
        Index("ix_telemetry_device_id_ts_desc", "device_id", desc("ts")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("devices.device_id", ondelete="RESTRICT"),
        nullable=False,
    )
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    alarm_state: Mapped[str] = mapped_column(String(32), nullable=False)
    measurements: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    anomaly_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )


class User(Base):
    """Dashboard and API user account (deactivated via is_active, never deleted)."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "role IN ('admin', 'engineer', 'operator')",
            name="role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )
    all_devices_access: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    device_permissions: Mapped[list[UserDevicePermission]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    refresh_tokens: Mapped[list[RefreshToken]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserDevicePermission(Base):
    """Device-level access grant for a restricted user account."""

    __tablename__ = "user_device_permissions"

    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    device_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("devices.device_id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    user: Mapped[User] = relationship(back_populates="device_permissions")
    device: Mapped[Device] = relationship()


class RefreshToken(Base):
    """Issued JWT refresh token state for rotation and explicit revocation."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (Index("ix_refresh_tokens_user_id", "user_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    user: Mapped[User] = relationship(back_populates="refresh_tokens")


class Event(Base):
    """Advisory motor fault, sensor fault, or system event record."""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint(
            "category IN ('motor_fault', 'sensor_fault', 'system')",
            name="category",
        ),
        CheckConstraint(
            "severity IN ('info', 'warning', 'critical')",
            name="severity",
        ),
        Index("ix_events_device_id_ts_desc", "device_id", desc("ts")),
        Index(
            "uq_events_open_device_code",
            "device_id",
            "code",
            unique=True,
            postgresql_where=text("cleared_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("devices.device_id", ondelete="RESTRICT"),
        nullable=False,
    )
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    cleared_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    acknowledged_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reset_by: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reset_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class AuditLog(Base):
    """Immutable audit trail for authentication and authorized operator actions."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[str] = mapped_column(String(128), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class DeadLetter(Base):
    """Rejected or malformed MQTT ingestion messages logged for diagnostics."""

    __tablename__ = "dead_letter"
    __table_args__ = (
        Index("ix_dead_letter_received_at_desc", desc("received_at")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    topic: Mapped[str] = mapped_column(String(255), nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_raw: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
