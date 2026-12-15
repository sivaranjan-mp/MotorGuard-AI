"""Tests for ML dataset builder, leakage-free split, reproducibility, reports, and CWRU."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from scipy.io import savemat
from sqlalchemy import create_engine, text

from ml.cwru import load_cwru_dataset
from ml.dataset import (
    build_time_windows,
    load_ground_truth_csv,
    load_telemetry_from_csv,
    load_telemetry_from_db,
)
from ml.evaluate import evaluate_anomaly_model, write_evaluation_reports
from ml.pipeline import generate_simulated_benchmark_dataset, run_training_and_evaluation
from ml.train import (
    load_model_package,
    score_feature_matrix,
    time_ordered_split_with_gap,
    train_isolation_forest,
    windows_to_matrix,
)


def test_no_data_leakage_between_train_and_test_windows(tmp_path: Path) -> None:
    """Train and test windows must be chronologically ordered with a non-overlapping gap."""
    records, gt = generate_simulated_benchmark_dataset(tmp_path / "sim", seed=42)
    dataset = build_time_windows(
        records, gt, window_seconds=10.0, stride_seconds=5.0, min_samples=5
    )

    split = time_ordered_split_with_gap(dataset.windows, train_fraction=0.55, gap_seconds=30.0)
    assert len(split.train_windows) > 0
    assert len(split.test_windows) > 0

    # Normal-only training guarantee
    assert all(not w.is_anomaly for w in split.train_windows)

    # Strict temporal ordering and zero overlap between ANY train and test window
    max_train_end = max(w.end_ts for w in split.train_windows)
    min_test_start = min(w.start_ts for w in split.test_windows)
    assert max_train_end < min_test_start
    assert (min_test_start - max_train_end).total_seconds() >= 30.0

    # Pairwise check across every train/test pair
    for tr in split.train_windows:
        for te in split.test_windows:
            assert tr.end_ts < te.start_ts


def test_training_and_evaluation_are_reproducible_with_same_seed(tmp_path: Path) -> None:
    """Same random_state yields identical thresholds, scores, metrics, and packaged metadata."""
    records, gt = generate_simulated_benchmark_dataset(tmp_path / "sim", seed=42)

    split1, model1, report1 = run_training_and_evaluation(
        records=records,
        ground_truth=gt,
        artifacts_dir=tmp_path / "run1" / "artifacts",
        reports_dir=tmp_path / "run1" / "reports",
        random_state=42,
    )
    _split2, model2, report2 = run_training_and_evaluation(
        records=records,
        ground_truth=gt,
        artifacts_dir=tmp_path / "run2" / "artifacts",
        reports_dir=tmp_path / "run2" / "reports",
        random_state=42,
    )

    assert model1.anomaly_score_threshold == model2.anomaly_score_threshold
    assert report1.to_dict() == report2.to_dict()
    assert report1.f1 > 0.7

    # Reload packaged joblib + metadata and verify identical scoring
    reloaded = load_model_package(
        tmp_path / "run1" / "artifacts" / "isolation_forest.joblib",
        tmp_path / "run1" / "artifacts" / "isolation_forest_metadata.json",
    )
    x_test = windows_to_matrix(split1.test_windows, reloaded.feature_names)
    scores_live = score_feature_matrix(model1, x_test)
    scores_reloaded = score_feature_matrix(reloaded, x_test)
    np.testing.assert_allclose(scores_live, scores_reloaded, atol=1e-12)

    # Verify report contents & simulated-data disclaimer
    md_text = (tmp_path / "run1" / "reports" / "evaluation_report.md").read_text(encoding="utf-8")
    assert "SIMULATED DATA ONLY" in md_text
    assert "do NOT represent real motor performance" in md_text

    meta_json = json.loads(
        (tmp_path / "run1" / "artifacts" / "isolation_forest_metadata.json").read_text(
            encoding="utf-8"
        )
    )
    assert meta_json["simulated_data_only"] is True
    assert len(meta_json["feature_names"]) == 18
    assert meta_json["model_version"] == "1.0.0"
    assert "thresholds" in meta_json
    assert "training_data_summary" in meta_json


def test_dataset_loaders_csv_and_sqlite_db(tmp_path: Path) -> None:
    """Dataset builder supports CSV export format and SQLAlchemy database rows."""
    t0 = datetime(2026, 12, 14, 1, 0, 0, tzinfo=UTC)
    csv_path = tmp_path / "telemetry.csv"
    gt_path = tmp_path / "gt.csv"

    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "device_id",
                "ts",
                "state",
                "alarm_state",
                "temperature_c",
                "temperature_c_status",
                "rpm",
                "rpm_status",
                "frequency_hz",
                "frequency_hz_status",
                "voltage_v",
                "voltage_v_status",
                "current_a",
                "current_a_status",
                "vibration_rms_g",
                "vibration_rms_g_status",
            ]
        )
        for i in range(12):
            writer.writerow(
                [
                    "MG-DEV-001",
                    (t0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "running",
                    "normal",
                    45.0 + 0.1 * i,
                    "ok",
                    1440.0,
                    "ok",
                    50.0,
                    "ok",
                    230.0,
                    "ok",
                    3.8,
                    "ok",
                    0.12,
                    "ok",
                ]
            )

    with gt_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp", "device_id", "scenario", "label", "simulated"])
        for i in range(12):
            writer.writerow(
                [
                    (t0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "MG-DEV-001",
                    "normal",
                    "normal",
                    "true",
                ]
            )

    csv_records = load_telemetry_from_csv(csv_path)
    gt_records = load_ground_truth_csv(gt_path)
    assert len(csv_records) == 12
    ds = build_time_windows(
        csv_records, gt_records, window_seconds=5.0, stride_seconds=3.0, min_samples=4
    )
    assert len(ds.windows) >= 2

    # SQLite DB loader check
    db_path = tmp_path / "tel.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE telemetry ("
                    "id INTEGER PRIMARY KEY, device_id TEXT, ts TEXT, "
                    "state TEXT, alarm_state TEXT, measurements TEXT)"
                )
            )
            for rec in csv_records:
                conn.execute(
                    text(
                        "INSERT INTO telemetry (device_id, ts, state, alarm_state, measurements) "
                        "VALUES (:d, :ts, :st, :al, :m)"
                    ),
                    {
                        "d": rec.device_id,
                        "ts": rec.ts.isoformat(),
                        "st": rec.state,
                        "al": rec.alarm_state,
                        "m": json.dumps(rec.measurements),
                    },
                )
        db_records = load_telemetry_from_db(engine, device_id="MG-DEV-001")
        assert len(db_records) == 12
        assert db_records[0].measurements["temperature_c"]["value"] == pytest.approx(45.0)
    finally:
        engine.dispose()


def test_cwru_loader_skips_missing_and_parses_local_mat_file(tmp_path: Path) -> None:
    """CWRU loader never fabricates data when missing, and parses real .mat arrays if provided."""
    missing = load_cwru_dataset(tmp_path / "does_not_exist")
    assert missing.available is False
    assert "skipping" in missing.message.lower()
    assert missing.samples == []

    # Save a valid local .mat fixture mimicking CWRU DE_time channel
    mat_dir = tmp_path / "cwru_local"
    mat_dir.mkdir()
    fs = 12000.0
    t = np.arange(4096, dtype=np.float64) / fs
    sig = 0.5 * np.sin(2.0 * np.pi * 120.0 * t)
    savemat(str(mat_dir / "97.mat"), {"X097_DE_time": sig.reshape(-1, 1)})

    loaded = load_cwru_dataset(mat_dir, sample_rate_hz=fs)
    assert loaded.available is True
    assert len(loaded.samples) == 1
    assert loaded.samples[0].channel_key == "X097_DE_time"
    assert loaded.samples[0].dominant_freq_hz == pytest.approx(120.0, abs=3.0)


def test_train_rejects_anomalous_windows_and_evaluate_writes_reports(tmp_path: Path) -> None:
    """IsolationForest trainer rejects any anomalous window in training set."""
    records, gt = generate_simulated_benchmark_dataset(tmp_path / "sim", seed=42)
    ds = build_time_windows(records, gt)
    anomalous = [w for w in ds.windows if w.is_anomaly]
    assert anomalous
    with pytest.raises(ValueError, match="NORMAL windows only"):
        train_isolation_forest(anomalous[:5])

    # Quick smoke check of write_evaluation_reports
    split = time_ordered_split_with_gap(ds.windows, train_fraction=0.55, gap_seconds=30.0)
    model = train_isolation_forest(split.train_windows, random_state=42)
    rep = evaluate_anomaly_model(model, split.test_windows, scenario_onsets=ds.scenario_onsets)
    write_evaluation_reports(
        rep,
        markdown_path=tmp_path / "r.md",
        json_path=tmp_path / "r.json",
    )
    assert (tmp_path / "r.md").is_file()
    assert (tmp_path / "r.json").is_file()
