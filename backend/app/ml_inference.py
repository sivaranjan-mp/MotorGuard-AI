"""Backend inference wrapper for packaged Isolation Forest anomaly detection."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import joblib
import numpy as np

ANOMALY_EVENT_CODE = "ANOMALY_SCORE_HIGH"
ANOMALY_EVENT_MESSAGE = "possible abnormal pattern, inspection recommended"
ANOMALY_CLEAR_MESSAGE = "anomaly score returned below threshold"


@dataclass(frozen=True, slots=True)
class AnomalyInferenceResult:
    """Advisory anomaly score in [0.0, 1.0] computed from a telemetry window."""

    anomaly_score: float
    is_anomalous: bool
    threshold: float
    clear_threshold: float
    model_version: str


def _ok_float(measurements: Mapping[str, Mapping[str, Any]], key: str) -> float | None:
    reading = measurements.get(key)
    if not isinstance(reading, Mapping):
        return None
    if reading.get("status") != "ok":
        return None
    val = reading.get("value")
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    return fval if math.isfinite(fval) else None


def _linear_slope_per_minute(timestamps: Sequence[datetime], values: Sequence[float]) -> float:
    if len(timestamps) < 2 or len(timestamps) != len(values):
        return 0.0
    t0 = timestamps[0]
    xs = np.array([(ts - t0).total_seconds() / 60.0 for ts in timestamps], dtype=np.float64)
    ys = np.array(values, dtype=np.float64)
    if float(xs[-1] - xs[0]) <= 1e-9:
        return 0.0
    x_c = xs - np.mean(xs)
    denom = float(np.sum(np.square(x_c)))
    if denom <= 1e-12:
        return 0.0
    y_c = ys - np.mean(ys)
    return float(np.sum(x_c * y_c) / denom)


def extract_window_features(
    records: Sequence[tuple[datetime, Mapping[str, Mapping[str, Any]]]],
    *,
    fallback_values: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Compute canonical telemetry window features matching `ml.features`."""
    if not records:
        raise ValueError("Telemetry window must contain at least one record")

    ordered = sorted(records, key=lambda r: r[0])
    fb = fallback_values or {}

    temps: list[float] = []
    temp_ts: list[datetime] = []
    rpms: list[float] = []
    freqs: list[float] = []
    voltages: list[float] = []
    voltage_unbalances: list[float] = []
    currents: list[float] = []
    current_unbalances: list[float] = []
    vib_rms: list[float] = []
    vib_peak: list[float] = []
    vib_cf: list[float] = []
    vib_kurt: list[float] = []

    for ts, meas in ordered:
        t_val = _ok_float(meas, "temperature_c")
        if t_val is not None:
            temps.append(t_val)
            temp_ts.append(ts)

        r_val = _ok_float(meas, "rpm")
        if r_val is not None:
            rpms.append(r_val)

        f_val = _ok_float(meas, "frequency_hz")
        if f_val is not None:
            freqs.append(f_val)

        v_1p = _ok_float(meas, "voltage_v")
        v_3p = [
            v
            for k in ("voltage_v_l1", "voltage_v_l2", "voltage_v_l3")
            if (v := _ok_float(meas, k)) is not None
        ]
        if v_3p:
            avg_v = sum(v_3p) / len(v_3p)
            voltages.extend(v_3p)
            if avg_v > 1.0:
                voltage_unbalances.append(max(abs(v - avg_v) for v in v_3p) / avg_v)
        elif v_1p is not None:
            voltages.append(v_1p)
            voltage_unbalances.append(0.0)

        i_1p = _ok_float(meas, "current_a")
        i_3p = [
            c
            for k in ("current_a_l1", "current_a_l2", "current_a_l3")
            if (c := _ok_float(meas, k)) is not None
        ]
        if i_3p:
            avg_i = sum(i_3p) / len(i_3p)
            currents.extend(i_3p)
            if avg_i > 0.1:
                current_unbalances.append(max(abs(c - avg_i) for c in i_3p) / avg_i)
        elif i_1p is not None:
            currents.append(i_1p)
            current_unbalances.append(0.0)

        vr = _ok_float(meas, "vibration_rms_g")
        if vr is not None:
            vib_rms.append(vr)
        vp = _ok_float(meas, "vibration_peak_g")
        if vp is not None:
            vib_peak.append(vp)
        vcf = _ok_float(meas, "vibration_crest_factor")
        if vcf is not None:
            vib_cf.append(vcf)
        vk = _ok_float(meas, "vibration_kurtosis")
        if vk is not None:
            vib_kurt.append(vk)

    def _mean(vals: list[float], key: str) -> float:
        return float(np.mean(vals)) if vals else float(fb.get(key, 0.0))

    def _std(vals: list[float], key: str) -> float:
        return float(np.std(vals)) if len(vals) >= 2 else float(fb.get(key, 0.0))

    temp_rate = (
        _linear_slope_per_minute(temp_ts, temps)
        if len(temps) >= 2
        else float(fb.get("temp_rate_c_per_min", 0.0))
    )

    return {
        "temp_mean": _mean(temps, "temp_mean"),
        "temp_std": _std(temps, "temp_std"),
        "temp_rate_c_per_min": temp_rate,
        "rpm_mean": _mean(rpms, "rpm_mean"),
        "rpm_std": _std(rpms, "rpm_std"),
        "freq_mean": _mean(freqs, "freq_mean"),
        "freq_std": _std(freqs, "freq_std"),
        "voltage_mean": _mean(voltages, "voltage_mean"),
        "voltage_min": float(np.min(voltages)) if voltages else float(fb.get("voltage_min", 0.0)),
        "voltage_unbalance_ratio": (
            float(np.mean(voltage_unbalances))
            if voltage_unbalances
            else float(fb.get("voltage_unbalance_ratio", 0.0))
        ),
        "current_mean": _mean(currents, "current_mean"),
        "current_max": float(np.max(currents)) if currents else float(fb.get("current_max", 0.0)),
        "current_unbalance_ratio": (
            float(np.mean(current_unbalances))
            if current_unbalances
            else float(fb.get("current_unbalance_ratio", 0.0))
        ),
        "vib_rms_mean": _mean(vib_rms, "vib_rms_mean"),
        "vib_rms_max": float(np.max(vib_rms)) if vib_rms else float(fb.get("vib_rms_max", 0.0)),
        "vib_peak_max": float(np.max(vib_peak)) if vib_peak else float(fb.get("vib_peak_max", 0.0)),
        "vib_crest_mean": _mean(vib_cf, "vib_crest_mean"),
        "vib_kurtosis_mean": _mean(vib_kurt, "vib_kurtosis_mean"),
    }


class AnomalyDetector:
    """Thread-safe stateless scorer wrapping a packaged Isolation Forest joblib bundle."""

    def __init__(
        self,
        bundle: Mapping[str, Any],
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self._scaler: Any = bundle["scaler"]
        self._estimator: Any = bundle["estimator"]
        self._feature_names: tuple[str, ...] = tuple(str(name) for name in bundle["feature_names"])
        self._calibration_center: float = float(bundle["calibration_center"])
        self._calibration_span: float = float(bundle["calibration_span"])
        self._threshold: float = float(bundle["anomaly_score_threshold"])
        thresholds_meta = (
            metadata.get("thresholds", {}) if isinstance(metadata, Mapping) else {}
        )
        self._clear_threshold: float = float(
            thresholds_meta.get("clear_score_threshold", max(0.35, self._threshold - 0.08))
        )
        self._model_version: str = str(bundle.get("model_version", "1.0.0"))
        self._feature_medians: dict[str, float] = {
            str(k): float(v) for k, v in dict(bundle.get("feature_medians", {})).items()
        }

    @property
    def feature_names(self) -> tuple[str, ...]:
        """Return ordered feature names expected by the packaged estimator."""
        return self._feature_names

    @property
    def threshold(self) -> float:
        """Return anomaly threshold in [0.0, 1.0]."""
        return self._threshold

    @property
    def clear_threshold(self) -> float:
        """Return clear hysteresis threshold in [0.0, 1.0]."""
        return self._clear_threshold

    def score_window(
        self,
        records: Sequence[tuple[datetime, Mapping[str, Mapping[str, Any]]]],
    ) -> AnomalyInferenceResult:
        """Compute normalized anomaly_score in [0.0, 1.0] for one telemetry window."""
        features = extract_window_features(records, fallback_values=self._feature_medians)
        values = [
            float(features.get(name, self._feature_medians.get(name, 0.0)))
            for name in self._feature_names
        ]
        row = np.array([values], dtype=np.float64)
        x_scaled = self._scaler.transform(row)
        raw = -float(self._estimator.decision_function(x_scaled)[0])
        scaled = 0.5 + (raw - self._calibration_center) / (2.0 * max(self._calibration_span, 1e-6))
        score = round(max(0.0, min(1.0, scaled)), 4)
        return AnomalyInferenceResult(
            anomaly_score=score,
            is_anomalous=(score >= self._threshold),
            threshold=self._threshold,
            clear_threshold=self._clear_threshold,
            model_version=self._model_version,
        )


def load_anomaly_detector(
    model_path: Path | str,
    metadata_path: Path | str | None = None,
) -> AnomalyDetector:
    """Load packaged joblib model (and optional metadata JSON) into an AnomalyDetector."""
    mpath = Path(model_path)
    bundle = joblib.load(mpath)
    meta: dict[str, Any] | None = None
    if metadata_path is not None:
        meta_p = Path(metadata_path)
        if meta_p.is_file():
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
    return AnomalyDetector(bundle, meta)
