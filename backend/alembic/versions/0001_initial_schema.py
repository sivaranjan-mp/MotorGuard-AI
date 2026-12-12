"""Initial schema for MotorGuard AI.

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-12 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create core tables, constraints, and descending time-series indexes."""
    op.create_table(
        "motor_profiles",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("motor_type", sa.String(length=32), nullable=False),
        sa.Column("rated_voltage_v", sa.Float(), nullable=False),
        sa.Column("rated_current_a", sa.Float(), nullable=False),
        sa.Column("rated_frequency_hz", sa.Float(), nullable=False),
        sa.Column("rated_speed_rpm", sa.Float(), nullable=False),
        sa.Column("pole_count", sa.Integer(), nullable=False),
        sa.Column("duty_class", sa.String(length=32), nullable=False),
        sa.Column("thresholds", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "id ~ '^MG-MOTOR-[0-9]{3}$'",
            name="id_format",
        ),
        sa.CheckConstraint(
            "motor_type IN ('single_phase', 'three_phase')",
            name="motor_type",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_motor_profiles"),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "role IN ('admin', 'engineer', 'operator')",
            name="role",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("username", name="uq_users_username"),
    )

    op.create_table(
        "devices",
        sa.Column("device_id", sa.String(length=32), nullable=False),
        sa.Column("motor_profile_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("plant", sa.String(length=128), nullable=False),
        sa.Column("line", sa.String(length=128), nullable=False),
        sa.Column("machine", sa.String(length=128), nullable=False),
        sa.Column("firmware_version", sa.String(length=64), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "device_id ~ '^MG-DEV-[0-9]{3}$'",
            name="device_id_format",
        ),
        sa.ForeignKeyConstraint(
            ["motor_profile_id"],
            ["motor_profiles.id"],
            name="fk_devices_motor_profile_id_motor_profiles",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("device_id", name="pk_devices"),
    )

    op.create_table(
        "telemetry",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=32), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(length=32), nullable=False),
        sa.Column("alarm_state", sa.String(length=32), nullable=False),
        sa.Column("measurements", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('running', 'stopped', 'starting', 'tripped', 'unknown')",
            name="state",
        ),
        sa.CheckConstraint(
            "alarm_state IN ('normal', 'warning', 'critical')",
            name="alarm_state",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.device_id"],
            name="fk_telemetry_device_id_devices",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_telemetry"),
        sa.UniqueConstraint("device_id", "ts", name="uq_telemetry_device_ts"),
    )
    op.create_index(
        "ix_telemetry_device_id_ts_desc",
        "telemetry",
        ["device_id", sa.desc("ts")],
        unique=False,
    )

    op.create_table(
        "events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("device_id", sa.String(length=32), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("acknowledged_by", sa.Integer(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reset_by", sa.Integer(), nullable=True),
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "category IN ('motor_fault', 'sensor_fault', 'system')",
            name="category",
        ),
        sa.CheckConstraint(
            "severity IN ('info', 'warning', 'critical')",
            name="severity",
        ),
        sa.ForeignKeyConstraint(
            ["acknowledged_by"],
            ["users.id"],
            name="fk_events_acknowledged_by_users",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.device_id"],
            name="fk_events_device_id_devices",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reset_by"],
            ["users.id"],
            name="fk_events_reset_by_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_events"),
    )
    op.create_index(
        "ix_events_device_id_ts_desc",
        "events",
        ["device_id", sa.desc("ts")],
        unique=False,
    )

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "ts",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=128), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_audit_log_user_id_users",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_audit_log"),
    )


def downgrade() -> None:
    """Drop all tables and indexes created by this migration, leaving an empty DB."""
    op.drop_table("audit_log")
    op.drop_index("ix_events_device_id_ts_desc", table_name="events")
    op.drop_table("events")
    op.drop_index("ix_telemetry_device_id_ts_desc", table_name="telemetry")
    op.drop_table("telemetry")
    op.drop_table("devices")
    op.drop_table("users")
    op.drop_table("motor_profiles")
