"""Add device status/alarm_state, event cleared_at/open-unique index, and dead_letter table.

Revision ID: 0002_ingestion_and_rules_schema
Revises: 0001_initial_schema
Create Date: 2026-12-13 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_ingestion_and_rules_schema"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Apply ingestion and rules engine schema additions."""
    op.add_column(
        "devices",
        sa.Column(
            "status",
            sa.String(length=16),
            server_default=sa.text("'unknown'"),
            nullable=False,
        ),
    )
    op.add_column(
        "devices",
        sa.Column(
            "alarm_state",
            sa.String(length=32),
            server_default=sa.text("'normal'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_devices_status",
        "devices",
        "status IN ('online', 'offline', 'unknown')",
    )
    op.create_check_constraint(
        "ck_devices_alarm_state",
        "devices",
        "alarm_state IN ('normal', 'warning', 'critical')",
    )

    op.add_column(
        "events",
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "uq_events_open_device_code",
        "events",
        ["device_id", "code"],
        unique=True,
        postgresql_where=sa.text("cleared_at IS NULL"),
    )

    op.create_table(
        "dead_letter",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("topic", sa.String(length=255), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=True),
        sa.Column("payload_raw", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_dead_letter"),
    )
    op.create_index(
        "ix_dead_letter_received_at_desc",
        "dead_letter",
        [sa.desc("received_at")],
        unique=False,
    )


def downgrade() -> None:
    """Revert ingestion and rules engine schema additions."""
    op.drop_index("ix_dead_letter_received_at_desc", table_name="dead_letter")
    op.drop_table("dead_letter")

    op.drop_index("uq_events_open_device_code", table_name="events")
    op.drop_column("events", "cleared_at")

    op.drop_constraint("ck_devices_alarm_state", "devices", type_="check")
    op.drop_constraint("ck_devices_status", "devices", type_="check")
    op.drop_column("devices", "alarm_state")
    op.drop_column("devices", "status")
