"""Bridge to the canonical Pydantic v2 telemetry contract and shared ML features."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"


def ensure_import_paths() -> None:
    """Ensure repo root (for `ml`) and `backend` (for `app`) are importable."""
    repo_str = str(REPO_ROOT)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)
    backend_str = str(BACKEND_DIR)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)


ensure_import_paths()

from app.schemas.telemetry import (  # noqa: E402
    DEVICE_ID_PATTERN,
    MEASUREMENT_UNITS,
    MOTOR_PROFILE_ID_PATTERN,
    SEMVER_PATTERN,
    AlarmState,
    MeasurementKey,
    MeasurementReading,
    MeasurementStatus,
    MeasurementUnit,
    MotorState,
    TelemetryPayload,
)
from ml.features import VibrationFeatures, extract_vibration_features  # noqa: E402

__all__ = [
    "DEVICE_ID_PATTERN",
    "MEASUREMENT_UNITS",
    "MOTOR_PROFILE_ID_PATTERN",
    "SEMVER_PATTERN",
    "AlarmState",
    "MeasurementKey",
    "MeasurementReading",
    "MeasurementStatus",
    "MeasurementUnit",
    "MotorState",
    "TelemetryPayload",
    "VibrationFeatures",
    "ensure_import_paths",
    "extract_vibration_features",
]
