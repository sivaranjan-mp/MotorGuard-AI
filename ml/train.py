"""Isolation Forest anomaly detection training with leakage-free time split and packaging."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import numpy.typing as npt
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

from ml.dataset import TelemetryWindow
from ml.features import TELEMETRY_WINDOW_FEATURE_NAMES


@dataclass(frozen=True, slots=True)
class TimeSplitResult:
    """Chronological train/test split separated by an explicit temporal gap."""

    train_windows: list[TelemetryWindow]
    test_windows: list[TelemetryWindow]
    split_cutoff_ts: datetime
    gap_end_ts: datetime


@dataclass(frozen=True, slots=True)
class TrainedAnomalyModel:
    """Packaged Isolation Forest pipeline, calibration bounds, and metadata."""

    scaler: StandardScaler
    estimator: IsolationForest
    feature_names: tuple[str, ...]
    calibration_center: float
    calibration_span: float
    anomaly_score_threshold: float
    metadata: dict[str, Any]


def time_ordered_split_with_gap(
    windows: Sequence[TelemetryWindow],
    *,
    train_fraction: float = 0.55,
    gap_seconds: float = 30.0,
) -> TimeSplitResult:
    """Split windows chronologically into normal-only train and held-out test with a gap.

    Guarantees:
    - Never shuffles windows.
    - Train windows contain ONLY `is_anomaly == False`.
    - `max(w.end_ts for w in train_windows) < min(w.start_ts for w in test_windows)` with
      at least `gap_seconds` separation to eliminate overlapping-window data leakage.
    """
    if not (0.1 <= train_fraction <= 0.9):
        raise ValueError("train_fraction must be in [0.1, 0.9]")
    if gap_seconds <= 0.0:
        raise ValueError("gap_seconds must be > 0 to prevent window overlap leakage")
    if not windows:
        raise ValueError("Cannot split empty window sequence")

    ordered = sorted(windows, key=lambda w: (w.start_ts, w.end_ts, w.device_id))
    normal_windows = [w for w in ordered if not w.is_anomaly]
    if len(normal_windows) < 4:
        raise ValueError("At least 4 normal windows are required for time-ordered splitting")

    cutoff_idx = max(1, min(len(normal_windows) - 2, int(len(normal_windows) * train_fraction)))
    split_cutoff_ts = normal_windows[cutoff_idx - 1].end_ts
    from datetime import timedelta

    gap_end_ts = split_cutoff_ts + timedelta(seconds=gap_seconds)

    train_windows = [
        w for w in ordered if not w.is_anomaly and w.end_ts <= split_cutoff_ts
    ]
    test_windows = [w for w in ordered if w.start_ts >= gap_end_ts]

    if not train_windows:
        raise ValueError("No normal training windows remained before split cutoff")
    if not test_windows:
        raise ValueError("No test windows remained after gap_end_ts")

    # Enforce strict non-overlap invariant
    assert max(w.end_ts for w in train_windows) <= split_cutoff_ts < gap_end_ts <= min(
        w.start_ts for w in test_windows
    )

    return TimeSplitResult(
        train_windows=train_windows,
        test_windows=test_windows,
        split_cutoff_ts=split_cutoff_ts,
        gap_end_ts=gap_end_ts,
    )


def windows_to_matrix(
    windows: Sequence[TelemetryWindow],
    feature_names: Sequence[str],
) -> npt.NDArray[np.float64]:
    """Convert telemetry windows into a 2D float64 feature matrix in canonical feature order."""
    rows = [
        [float(w.features.get(name, 0.0)) for name in feature_names]
        for w in windows
    ]
    return np.asarray(rows, dtype=np.float64)


def raw_to_anomaly_score(
    raw_scores: npt.NDArray[np.float64],
    *,
    calibration_center: float,
    calibration_span: float,
) -> npt.NDArray[np.float64]:
    """Map IsolationForest `-decision_function` scores deterministically into [0.0, 1.0].

    Note: `decision_function == 0` (raw == 0.0) maps to 0.5 when center == 0.0.
    """
    scaled = 0.5 + (raw_scores - calibration_center) / (2.0 * max(calibration_span, 1e-6))
    return np.asarray(np.clip(scaled, 0.0, 1.0), dtype=np.float64)


def train_isolation_forest(
    train_windows: Sequence[TelemetryWindow],
    *,
    feature_names: Sequence[str] = TELEMETRY_WINDOW_FEATURE_NAMES,
    random_state: int = 42,
    n_estimators: int = 200,
    contamination: float = 0.01,
    model_version: str = "1.0.0",
    window_seconds: float = 10.0,
    stride_seconds: float = 5.0,
    created_at: datetime | None = None,
) -> TrainedAnomalyModel:
    """Fit StandardScaler + IsolationForest strictly on NORMAL windows."""
    if not train_windows:
        raise ValueError("train_windows must not be empty")
    if any(w.is_anomaly for w in train_windows):
        raise ValueError("Isolation Forest must be trained on NORMAL windows only")

    fnames = tuple(feature_names)
    x_train = windows_to_matrix(train_windows, fnames)

    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(x_train)

    estimator = IsolationForest(
        n_estimators=n_estimators,
        contamination=contamination,
        random_state=random_state,
    )
    estimator.fit(x_scaled)

    # Calibrate mapping using ONLY training normal windows
    raw_train = -np.asarray(estimator.decision_function(x_scaled), dtype=np.float64)
    calibration_center = 0.0
    calibration_span = max(float(np.quantile(np.abs(raw_train), 0.98)), 0.15)
    train_scores = raw_to_anomaly_score(
        raw_train,
        calibration_center=calibration_center,
        calibration_span=calibration_span,
    )
    anomaly_threshold = round(max(0.50, float(np.quantile(train_scores, 0.99))), 4)

    ts_now = (created_at or datetime.now(UTC)).astimezone(UTC)
    feature_medians = {
        name: float(np.median(x_train[:, idx])) for idx, name in enumerate(fnames)
    }

    metadata: dict[str, Any] = {
        "model_version": model_version,
        "algorithm": "IsolationForest",
        "advisory_only": True,
        "simulated_data_only": True,
        "created_at": ts_now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "random_state": random_state,
        "n_estimators": n_estimators,
        "contamination": contamination,
        "window_seconds": window_seconds,
        "stride_seconds": stride_seconds,
        "feature_names": list(fnames),
        "feature_medians": feature_medians,
        "training_data_summary": {
            "normal_window_count": len(train_windows),
            "devices": sorted({w.device_id for w in train_windows}),
            "start_ts": min(w.start_ts for w in train_windows).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_ts": max(w.end_ts for w in train_windows).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "thresholds": {
            "anomaly_score_threshold": anomaly_threshold,
            "clear_score_threshold": round(max(0.35, anomaly_threshold - 0.08), 4),
            "calibration_center": calibration_center,
            "calibration_span": calibration_span,
        },
    }

    return TrainedAnomalyModel(
        scaler=scaler,
        estimator=estimator,
        feature_names=fnames,
        calibration_center=calibration_center,
        calibration_span=calibration_span,
        anomaly_score_threshold=anomaly_threshold,
        metadata=metadata,
    )


def score_feature_matrix(
    model: TrainedAnomalyModel,
    x_matrix: npt.NDArray[np.float64],
) -> npt.NDArray[np.float64]:
    """Score a 2D feature matrix into anomaly scores in [0.0, 1.0]."""
    x_scaled = model.scaler.transform(x_matrix)
    raw = -np.asarray(model.estimator.decision_function(x_scaled), dtype=np.float64)
    return raw_to_anomaly_score(
        raw,
        calibration_center=model.calibration_center,
        calibration_span=model.calibration_span,
    )


def save_model_package(
    trained: TrainedAnomalyModel,
    model_path: Path,
    metadata_path: Path,
) -> None:
    """Persist joblib bundle and metadata JSON side-by-side."""
    model_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)

    bundle = {
        "scaler": trained.scaler,
        "estimator": trained.estimator,
        "feature_names": list(trained.feature_names),
        "calibration_center": trained.calibration_center,
        "calibration_span": trained.calibration_span,
        "anomaly_score_threshold": trained.anomaly_score_threshold,
        "model_version": trained.metadata["model_version"],
        "feature_medians": trained.metadata["feature_medians"],
    }
    joblib.dump(bundle, model_path)
    metadata_path.write_text(json.dumps(trained.metadata, indent=2) + "\n", encoding="utf-8")


def load_model_package(
    model_path: Path,
    metadata_path: Path | None = None,
) -> TrainedAnomalyModel:
    """Load packaged joblib model and optional metadata JSON."""
    bundle = joblib.load(model_path)
    meta: dict[str, Any] = {}
    if metadata_path is not None and metadata_path.is_file():
        meta = json.loads(metadata_path.read_text(encoding="utf-8"))

    return TrainedAnomalyModel(
        scaler=bundle["scaler"],
        estimator=bundle["estimator"],
        feature_names=tuple(bundle["feature_names"]),
        calibration_center=float(bundle["calibration_center"]),
        calibration_span=float(bundle["calibration_span"]),
        anomaly_score_threshold=float(bundle["anomaly_score_threshold"]),
        metadata=meta
        or {
            "model_version": bundle.get("model_version", "1.0.0"),
            "feature_names": list(bundle["feature_names"]),
            "feature_medians": bundle.get("feature_medians", {}),
            "thresholds": {"anomaly_score_threshold": float(bundle["anomaly_score_threshold"])},
        },
    )
