"""Telemetry dataset loading (CSV, JSONL, SQLAlchemy DB) and fixed time-window builder."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ml.features import extract_telemetry_window_features

_CSV_MEASUREMENT_CHANNELS: tuple[str, ...] = (
    "temperature_c",
    "rpm",
    "frequency_hz",
    "voltage_v",
    "current_a",
    "voltage_v_l1",
    "voltage_v_l2",
    "voltage_v_l3",
    "current_a_l1",
    "current_a_l2",
    "current_a_l3",
    "vibration_rms_g",
    "vibration_peak_g",
    "vibration_crest_factor",
    "vibration_kurtosis",
)


def parse_utc_iso(raw: str) -> datetime:
    """Parse ISO-8601 timestamp string into timezone-aware UTC datetime."""
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class TelemetryRecord:
    """Single telemetry tick loaded from JSONL, CSV, or database."""

    device_id: str
    ts: datetime
    state: str
    alarm_state: str
    measurements: Mapping[str, Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class GroundTruthRecord:
    """Single simulator ground-truth label row."""

    timestamp: datetime
    device_id: str
    scenario: str
    label: str
    simulated: bool


@dataclass(frozen=True, slots=True)
class TelemetryWindow:
    """Fixed-duration chronological feature window with ground-truth annotation."""

    device_id: str
    start_ts: datetime
    end_ts: datetime
    sample_count: int
    features: dict[str, float]
    is_anomaly: bool
    label: str
    scenario: str


@dataclass(frozen=True, slots=True)
class WindowedDataset:
    """Chronologically ordered feature windows plus scenario onset timestamps."""

    windows: list[TelemetryWindow]
    scenario_onsets: dict[tuple[str, str], datetime]


def load_ground_truth_csv(path: Path) -> list[GroundTruthRecord]:
    """Load simulator ground-truth CSV (`timestamp,device_id,scenario,label,simulated`)."""
    records: list[GroundTruthRecord] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            sim_raw = str(row.get("simulated", "true")).strip().lower()
            records.append(
                GroundTruthRecord(
                    timestamp=parse_utc_iso(str(row["timestamp"])),
                    device_id=str(row["device_id"]).strip(),
                    scenario=str(row["scenario"]).strip(),
                    label=str(row["label"]).strip(),
                    simulated=(sim_raw == "true"),
                )
            )
    records.sort(key=lambda r: (r.device_id, r.timestamp))
    return records


def load_telemetry_from_jsonl(path: Path) -> list[TelemetryRecord]:
    """Load telemetry records from JSON lines written by the simulator."""
    records: list[TelemetryRecord] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            doc = json.loads(stripped)
            records.append(
                TelemetryRecord(
                    device_id=str(doc["device_id"]),
                    ts=parse_utc_iso(str(doc["timestamp"])),
                    state=str(doc.get("state", "unknown")),
                    alarm_state=str(doc.get("alarm_state", "normal")),
                    measurements=dict(doc.get("measurements", {})),
                )
            )
    records.sort(key=lambda r: (r.device_id, r.ts))
    return records


def load_telemetry_from_csv(path: Path) -> list[TelemetryRecord]:
    """Load telemetry records from a CSV exported by `/api/v1/reports/motors/{id}.csv`."""
    records: list[TelemetryRecord] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            measurements: dict[str, dict[str, Any]] = {}
            for channel in _CSV_MEASUREMENT_CHANNELS:
                raw_val = row.get(channel, "")
                raw_status = row.get(f"{channel}_status", "")
                if raw_val == "" and raw_status == "":
                    continue
                if raw_val != "":
                    try:
                        parsed_val: float | None = float(raw_val)
                    except ValueError:
                        parsed_val = None
                else:
                    parsed_val = None
                measurements[channel] = {
                    "value": parsed_val,
                    "status": raw_status or ("ok" if parsed_val is not None else "missing"),
                }

            records.append(
                TelemetryRecord(
                    device_id=str(row["device_id"]).strip(),
                    ts=parse_utc_iso(str(row["ts"])),
                    state=str(row.get("state", "unknown")).strip(),
                    alarm_state=str(row.get("alarm_state", "normal")).strip(),
                    measurements=measurements,
                )
            )
    records.sort(key=lambda r: (r.device_id, r.ts))
    return records


def load_telemetry_from_db(
    source: str | Engine | Session,
    *,
    device_id: str | None = None,
) -> list[TelemetryRecord]:
    """Load chronological telemetry rows from a SQLAlchemy database URL, Engine, or Session."""
    query = "SELECT device_id, ts, state, alarm_state, measurements FROM telemetry"
    params: dict[str, Any] = {}
    if device_id is not None:
        query += " WHERE device_id = :device_id"
        params["device_id"] = device_id
    query += " ORDER BY device_id ASC, ts ASC"

    rows: list[Any] = []
    if isinstance(source, Session):
        rows = list(source.execute(text(query), params).fetchall())
    elif isinstance(source, Engine):
        with source.connect() as conn:
            rows = list(conn.execute(text(query), params).fetchall())
    else:
        engine = create_engine(source)
        try:
            with engine.connect() as conn:
                rows = list(conn.execute(text(query), params).fetchall())
        finally:
            engine.dispose()

    records: list[TelemetryRecord] = []
    for dev_id, ts_val, state_val, alarm_val, meas_raw in rows:
        ts_dt = parse_utc_iso(str(ts_val)) if not isinstance(ts_val, datetime) else (
            ts_val.replace(tzinfo=UTC) if ts_val.tzinfo is None else ts_val.astimezone(UTC)
        )
        meas_dict = (
            json.loads(meas_raw)
            if isinstance(meas_raw, str)
            else dict(meas_raw)
        )
        records.append(
            TelemetryRecord(
                device_id=str(dev_id),
                ts=ts_dt,
                state=str(state_val),
                alarm_state=str(alarm_val),
                measurements=meas_dict,
            )
        )
    return records


def build_time_windows(
    records: Sequence[TelemetryRecord],
    ground_truth: Sequence[GroundTruthRecord],
    *,
    window_seconds: float = 10.0,
    stride_seconds: float = 5.0,
    min_samples: int = 5,
    fallback_values: Mapping[str, float] | None = None,
) -> WindowedDataset:
    """Slice telemetry into fixed chronological windows and join ground-truth labels."""
    if window_seconds <= 0.0 or stride_seconds <= 0.0:
        raise ValueError("window_seconds and stride_seconds must be > 0")
    if min_samples < 1:
        raise ValueError("min_samples must be >= 1")

    gt_by_device: dict[str, dict[datetime, GroundTruthRecord]] = defaultdict(dict)
    scenario_onsets: dict[tuple[str, str], datetime] = {}
    for gt in ground_truth:
        gt_by_device[gt.device_id][gt.timestamp] = gt
        if gt.label != "normal":
            key = (gt.device_id, gt.scenario)
            existing = scenario_onsets.get(key)
            if existing is None or gt.timestamp < existing:
                scenario_onsets[key] = gt.timestamp

    recs_by_device: dict[str, list[TelemetryRecord]] = defaultdict(list)
    for rec in records:
        recs_by_device[rec.device_id].append(rec)

    win_delta = timedelta(seconds=window_seconds)
    stride_delta = timedelta(seconds=stride_seconds)
    windows: list[TelemetryWindow] = []

    for dev_id in sorted(recs_by_device.keys()):
        dev_recs = sorted(recs_by_device[dev_id], key=lambda r: r.ts)
        if not dev_recs:
            continue

        dev_gt = gt_by_device.get(dev_id, {})
        first_ts = dev_recs[0].ts
        last_ts = dev_recs[-1].ts

        cursor = first_ts
        while cursor + win_delta <= last_ts + timedelta(microseconds=1):
            win_end = cursor + win_delta
            in_window = [r for r in dev_recs if cursor <= r.ts <= win_end]
            if len(in_window) >= min_samples:
                features = extract_telemetry_window_features(
                    [(r.ts, r.measurements) for r in in_window],
                    fallback_values=fallback_values,
                )

                gt_in_window = [
                    gt
                    for ts, gt in dev_gt.items()
                    if cursor <= ts <= win_end
                ]
                if not gt_in_window:
                    # Also check exact record timestamps against ground truth map
                    gt_in_window = [dev_gt[r.ts] for r in in_window if r.ts in dev_gt]

                anomalous_gt = [gt for gt in gt_in_window if gt.label != "normal"]
                if anomalous_gt:
                    first_anom = min(anomalous_gt, key=lambda g: g.timestamp)
                    is_anomaly = True
                    label = first_anom.label
                    scenario = first_anom.scenario
                else:
                    is_anomaly = False
                    label = "normal"
                    scenario = gt_in_window[0].scenario if gt_in_window else "normal"

                windows.append(
                    TelemetryWindow(
                        device_id=dev_id,
                        start_ts=cursor,
                        end_ts=win_end,
                        sample_count=len(in_window),
                        features=features,
                        is_anomaly=is_anomaly,
                        label=label,
                        scenario=scenario,
                    )
                )
            cursor = cursor + stride_delta

    # Never random-shuffle: strictly sort chronologically.
    windows.sort(key=lambda w: (w.start_ts, w.end_ts, w.device_id))
    return WindowedDataset(windows=windows, scenario_onsets=scenario_onsets)
