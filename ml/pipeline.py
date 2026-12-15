"""End-to-end reproducible ML training, packaging, and evaluation pipeline (SIMULATED DATA)."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ml.cwru import load_cwru_dataset
from ml.dataset import (
    GroundTruthRecord,
    TelemetryRecord,
    build_time_windows,
    load_ground_truth_csv,
    load_telemetry_from_csv,
    load_telemetry_from_db,
    load_telemetry_from_jsonl,
)
from ml.evaluate import EvaluationReport, evaluate_anomaly_model, write_evaluation_reports
from ml.train import (
    TimeSplitResult,
    TrainedAnomalyModel,
    save_model_package,
    time_ordered_split_with_gap,
    train_isolation_forest,
)
from simulator.profiles import load_profiles
from simulator.runner import run_simulation
from simulator.scenarios import DeviceSimulationConfig, ScenarioName

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARTIFACTS_DIR = REPO_ROOT / "ml" / "artifacts"
DEFAULT_REPORTS_DIR = REPO_ROOT / "ml" / "reports"


def generate_simulated_benchmark_dataset(
    output_dir: Path,
    *,
    seed: int = 42,
) -> tuple[list[TelemetryRecord], list[GroundTruthRecord]]:
    """Generate deterministic multi-phase simulated telemetry + ground truth for ML."""
    output_dir.mkdir(parents=True, exist_ok=True)
    profiles = load_profiles()

    t_base = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)

    # Phase 1 (0 .. 1200s): Continuous normal baseline for train + held-out normal test
    normal_gt = output_dir / "normal_gt.csv"
    normal_jsonl = output_dir / "normal_telemetry.jsonl"
    run_simulation(
        [
            DeviceSimulationConfig(
                device_id="MG-DEV-001",
                motor_profile_id="MG-MOTOR-001",
                scenario=ScenarioName.NORMAL,
                seed=seed,
            ),
            DeviceSimulationConfig(
                device_id="MG-DEV-002",
                motor_profile_id="MG-MOTOR-002",
                scenario=ScenarioName.NORMAL,
                seed=seed + 1,
            ),
        ],
        profiles=profiles,
        rate_hz=1.0,
        duration_s=1200.0,
        start_time=t_base,
        ground_truth_csv=normal_gt,
        telemetry_jsonl=normal_jsonl,
        dry_run=True,
        sleep_between_ticks=False,
    )

    # Phase 2 (starts at t_base + 720s, strictly after train cutoff & gap): fault scenarios
    fault_start = t_base + timedelta(seconds=720)
    fault_gt = output_dir / "faults_gt.csv"
    fault_jsonl = output_dir / "faults_telemetry.jsonl"
    run_simulation(
        [
            DeviceSimulationConfig(
                device_id="MG-DEV-101",
                motor_profile_id="MG-MOTOR-001",
                scenario=ScenarioName.OVERHEATING,
                seed=seed + 10,
            ),
            DeviceSimulationConfig(
                device_id="MG-DEV-102",
                motor_profile_id="MG-MOTOR-001",
                scenario=ScenarioName.BEARING_WEAR,
                seed=seed + 11,
            ),
            DeviceSimulationConfig(
                device_id="MG-DEV-103",
                motor_profile_id="MG-MOTOR-001",
                scenario=ScenarioName.OVERLOAD,
                seed=seed + 12,
            ),
            DeviceSimulationConfig(
                device_id="MG-DEV-104",
                motor_profile_id="MG-MOTOR-001",
                scenario=ScenarioName.VOLTAGE_SAG,
                seed=seed + 13,
            ),
            DeviceSimulationConfig(
                device_id="MG-DEV-105",
                motor_profile_id="MG-MOTOR-002",
                scenario=ScenarioName.PHASE_LOSS,
                seed=seed + 14,
            ),
        ],
        profiles=profiles,
        rate_hz=1.0,
        duration_s=300.0,
        start_time=fault_start,
        ground_truth_csv=fault_gt,
        telemetry_jsonl=fault_jsonl,
        dry_run=True,
        sleep_between_ticks=False,
    )

    records = [
        *load_telemetry_from_jsonl(normal_jsonl),
        *load_telemetry_from_jsonl(fault_jsonl),
    ]
    ground_truth = [
        *load_ground_truth_csv(normal_gt),
        *load_ground_truth_csv(fault_gt),
    ]
    return records, ground_truth


def run_training_and_evaluation(
    *,
    records: Sequence[TelemetryRecord],
    ground_truth: Sequence[GroundTruthRecord],
    artifacts_dir: Path = DEFAULT_ARTIFACTS_DIR,
    reports_dir: Path = DEFAULT_REPORTS_DIR,
    random_state: int = 42,
    window_seconds: float = 10.0,
    stride_seconds: float = 5.0,
    gap_seconds: float = 30.0,
    train_fraction: float = 0.55,
    model_version: str = "1.0.0",
) -> tuple[TimeSplitResult, TrainedAnomalyModel, EvaluationReport]:
    """Build windows, split without leakage, train IsolationForest, save artifacts & reports."""
    dataset = build_time_windows(
        records,
        ground_truth,
        window_seconds=window_seconds,
        stride_seconds=stride_seconds,
        min_samples=5,
    )
    split = time_ordered_split_with_gap(
        dataset.windows,
        train_fraction=train_fraction,
        gap_seconds=gap_seconds,
    )
    trained = train_isolation_forest(
        split.train_windows,
        random_state=random_state,
        model_version=model_version,
        window_seconds=window_seconds,
        stride_seconds=stride_seconds,
    )
    report = evaluate_anomaly_model(
        trained,
        split.test_windows,
        scenario_onsets=dataset.scenario_onsets,
        stride_seconds=stride_seconds,
    )

    model_path = artifacts_dir / "isolation_forest.joblib"
    metadata_path = artifacts_dir / "isolation_forest_metadata.json"
    save_model_package(trained, model_path, metadata_path)

    write_evaluation_reports(
        report,
        markdown_path=reports_dir / "evaluation_report.md",
        json_path=reports_dir / "evaluation_report.json",
    )
    return split, trained, report


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for training and evaluating the MotorGuard AI anomaly detector."""
    parser = argparse.ArgumentParser(
        prog="python -m ml.pipeline",
        description="Train and evaluate MotorGuard AI Isolation Forest anomaly detector.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--telemetry-csv", type=Path, default=None)
    parser.add_argument("--telemetry-jsonl", type=Path, default=None)
    parser.add_argument("--database-url", type=str, default=None)
    parser.add_argument("--ground-truth-csv", type=Path, default=None)
    parser.add_argument("--cwru-path", type=Path, default=None)
    parser.add_argument("--artifacts-dir", type=Path, default=DEFAULT_ARTIFACTS_DIR)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    parser.add_argument(
        "--sim-cache-dir",
        type=Path,
        default=REPO_ROOT / "simulator" / "output" / "ml_bench",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.cwru_path is not None:
        cwru_res = load_cwru_dataset(args.cwru_path)
        print(cwru_res.message)

    if args.ground_truth_csv is not None and (
        args.telemetry_csv is not None
        or args.telemetry_jsonl is not None
        or args.database_url is not None
    ):
        gt = load_ground_truth_csv(args.ground_truth_csv)
        if args.telemetry_csv is not None:
            recs = load_telemetry_from_csv(args.telemetry_csv)
        elif args.telemetry_jsonl is not None:
            recs = load_telemetry_from_jsonl(args.telemetry_jsonl)
        else:
            recs = load_telemetry_from_db(str(args.database_url))
    else:
        recs, gt = generate_simulated_benchmark_dataset(args.sim_cache_dir, seed=args.seed)

    split, trained, report = run_training_and_evaluation(
        records=recs,
        ground_truth=gt,
        artifacts_dir=args.artifacts_dir,
        reports_dir=args.reports_dir,
        random_state=args.seed,
    )
    print(
        f"Train normal windows: {len(split.train_windows)}, "
        f"Test windows: {len(split.test_windows)}"
    )
    print(f"Threshold: {trained.anomaly_score_threshold:.4f}")
    print(
        f"Precision: {report.precision:.4f} | Recall: {report.recall:.4f} | "
        f"F1: {report.f1:.4f} | FAR/hr: {report.false_alarm_rate_per_hour:.2f}"
    )
    print(f"Confusion matrix: {report.confusion_matrix}")
    for sc_name, sc_res in report.detection_delay_by_scenario.items():
        print(
            f"Scenario {sc_name}: detected={sc_res.detected}, delay_s={sc_res.delay_seconds}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
