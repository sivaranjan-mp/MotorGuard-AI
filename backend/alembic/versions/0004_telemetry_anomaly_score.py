"""Add nullable anomaly_score column to telemetry table.

Revision ID: 0004_telemetry_anomaly_score
Revises: 0003_auth_and_device_permissions
Create Date: 2026-12-14 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_telemetry_anomaly_score"
down_revision: str | Sequence[str] | None = "0003_auth_and_device_permissions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add anomaly_score column to telemetry."""
    op.add_column(
        "telemetry",
        sa.Column("anomaly_score", sa.Float(), nullable=True),
    )


def downgrade() -> None:
    """Remove anomaly_score column from telemetry."""
    op.drop_column("telemetry", "anomaly_score")
