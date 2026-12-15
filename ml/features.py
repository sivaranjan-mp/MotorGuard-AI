"""Shared time-domain, frequency-domain, and telemetry-window feature formulas."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import numpy as np
import numpy.typing as npt

SignalInput = Sequence[float] | npt.NDArray[np.floating[Any]] | npt.NDArray[np.integer[Any]]
WindowType = Literal["hann", "rect"]

DEFAULT_FREQUENCY_BANDS_HZ: tuple[tuple[str, float, float], ...] = (
    ("low_0_100hz", 0.0, 100.0),
    ("mid_100_500hz", 100.0, 500.0),
    ("high_500_1000hz", 500.0, 1000.0),
)

TELEMETRY_WINDOW_FEATURE_NAMES: tuple[str, ...] = (
    "temp_mean",
    "temp_std",
    "temp_rate_c_per_min",
    "rpm_mean",
    "rpm_std",
    "freq_mean",
    "freq_std",
    "voltage_mean",
    "voltage_min",
    "voltage_unbalance_ratio",
    "current_mean",
    "current_max",
    "current_unbalance_ratio",
    "vib_rms_mean",
    "vib_rms_max",
    "vib_peak_max",
    "vib_crest_mean",
    "vib_kurtosis_mean",
)


@dataclass(frozen=True, slots=True)
class VibrationFeatures:
    """Time-domain vibration features matching the telemetry contract channels."""

    rms_g: float
    peak_g: float
    crest_factor: float
    kurtosis: float


@dataclass(frozen=True, slots=True)
class FftSpectrum:
    """Single-sided FFT magnitude spectrum with physical frequency axis in Hz."""

    frequencies_hz: npt.NDArray[np.float64]
    magnitudes: npt.NDArray[np.float64]


def _to_1d_float_array(samples: SignalInput) -> npt.NDArray[np.float64]:
    """Convert input samples into a validated, non-empty 1D finite float64 array."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError(f"vibration signal must be 1D, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError("vibration signal must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError("vibration signal must contain only finite values")
    return arr


def compute_rms(samples: SignalInput) -> float:
    """Compute Root Mean Square (RMS) amplitude in g."""
    arr = _to_1d_float_array(samples)
    return float(np.sqrt(np.mean(np.square(arr))))


def compute_peak(samples: SignalInput) -> float:
    """Compute zero-to-peak absolute amplitude in g."""
    arr = _to_1d_float_array(samples)
    return float(np.max(np.abs(arr)))


def compute_crest_factor(samples: SignalInput) -> float:
    """Compute dimensionless crest factor (peak / RMS), returning 0.0 when RMS is 0."""
    arr = _to_1d_float_array(samples)
    rms = float(np.sqrt(np.mean(np.square(arr))))
    if rms == 0.0:
        return 0.0
    peak = float(np.max(np.abs(arr)))
    return peak / rms


def compute_kurtosis(samples: SignalInput) -> float:
    """Compute Pearson kurtosis (fourth standardized moment; Gaussian = 3.0).

    Returns 0.0 for constant (zero-variance) signals.
    """
    arr = _to_1d_float_array(samples)
    centered = arr - np.mean(arr)
    variance = float(np.mean(np.square(centered)))
    if variance == 0.0:
        return 0.0
    fourth_moment = float(np.mean(np.power(centered, 4)))
    return fourth_moment / (variance * variance)


def extract_vibration_features(samples: SignalInput) -> VibrationFeatures:
    """Compute RMS, peak, crest factor, and Pearson kurtosis from acceleration samples."""
    arr = _to_1d_float_array(samples)
    rms_g = float(np.sqrt(np.mean(np.square(arr))))
    peak_g = float(np.max(np.abs(arr)))
    crest_factor = peak_g / rms_g if rms_g > 0.0 else 0.0

    centered = arr - np.mean(arr)
    variance = float(np.mean(np.square(centered)))
    kurtosis = (
        float(np.mean(np.power(centered, 4))) / (variance * variance) if variance > 0.0 else 0.0
    )

    return VibrationFeatures(
        rms_g=rms_g,
        peak_g=peak_g,
        crest_factor=crest_factor,
        kurtosis=kurtosis,
    )


def compute_fft_spectrum(
    samples: SignalInput,
    sample_rate_hz: float,
    *,
    window: WindowType = "hann",
    detrend: bool = True,
) -> FftSpectrum:
    """Compute single-sided amplitude FFT spectrum with windowing and coherent-gain scaling."""
    if sample_rate_hz <= 0.0 or not np.isfinite(sample_rate_hz):
        raise ValueError(f"sample_rate_hz must be finite and > 0, got {sample_rate_hz}")

    arr = _to_1d_float_array(samples)
    n = arr.size
    if detrend:
        arr = arr - np.mean(arr)

    if window == "hann":
        win = np.hanning(n)
    elif window == "rect":
        win = np.ones(n, dtype=np.float64)
    else:
        raise ValueError(f"Unsupported window type: {window}")

    coherent_gain = float(np.sum(win))
    if coherent_gain <= 0.0:
        win = np.ones(n, dtype=np.float64)
        coherent_gain = float(n)

    spectrum = np.fft.rfft(arr * win)
    freqs_hz = np.fft.rfftfreq(n, d=1.0 / float(sample_rate_hz))
    magnitudes = (2.0 / coherent_gain) * np.abs(spectrum)
    magnitudes[0] *= 0.5
    if n % 2 == 0 and magnitudes.size > 1:
        magnitudes[-1] *= 0.5

    return FftSpectrum(
        frequencies_hz=np.asarray(freqs_hz, dtype=np.float64),
        magnitudes=np.asarray(magnitudes, dtype=np.float64),
    )


def compute_dominant_frequency(
    frequencies_hz: npt.NDArray[np.float64],
    magnitudes: npt.NDArray[np.float64],
    *,
    min_freq_hz: float = 0.0,
) -> float:
    """Return the frequency (Hz) of the highest FFT magnitude bin >= min_freq_hz."""
    if frequencies_hz.shape != magnitudes.shape or frequencies_hz.size == 0:
        raise ValueError(
            "frequencies_hz and magnitudes must be non-empty arrays of identical shape"
        )

    mask = frequencies_hz >= min_freq_hz
    if not np.any(mask):
        return 0.0
    masked_freqs = frequencies_hz[mask]
    masked_mags = magnitudes[mask]
    max_val = float(np.max(masked_mags))
    if max_val <= 0.0:
        return 0.0
    peak_idx = int(np.argmax(masked_mags))
    return float(masked_freqs[peak_idx])


def compute_band_energies(
    frequencies_hz: npt.NDArray[np.float64],
    magnitudes: npt.NDArray[np.float64],
    bands: Sequence[tuple[str, float, float]] = DEFAULT_FREQUENCY_BANDS_HZ,
) -> dict[str, float]:
    """Compute spectral energy sum(magnitude^2) inside each [low_hz, high_hz) band."""
    if frequencies_hz.shape != magnitudes.shape or frequencies_hz.size == 0:
        raise ValueError(
            "frequencies_hz and magnitudes must be non-empty arrays of identical shape"
        )

    energies: dict[str, float] = {}
    for band_name, low_hz, high_hz in bands:
        if high_hz <= low_hz:
            raise ValueError(f"Band '{band_name}' must have high_hz > low_hz")
        mask = (frequencies_hz >= low_hz) & (frequencies_hz < high_hz)
        energies[band_name] = float(np.sum(np.square(magnitudes[mask])))
    return energies


def compute_temperature_rate_of_change(
    timestamps: Sequence[datetime],
    temperatures_c: Sequence[float],
) -> float:
    """Compute linear OLS temperature rate of change in degrees C per minute."""
    if len(timestamps) != len(temperatures_c):
        raise ValueError("timestamps and temperatures_c must have equal length")
    if len(timestamps) < 2:
        return 0.0

    t0 = timestamps[0]
    xs = np.array([(ts - t0).total_seconds() / 60.0 for ts in timestamps], dtype=np.float64)
    ys = np.array(temperatures_c, dtype=np.float64)
    if not np.all(np.isfinite(xs)) or not np.all(np.isfinite(ys)):
        raise ValueError("timestamps and temperatures_c must be finite")

    span = float(xs[-1] - xs[0])
    if span <= 1e-9:
        return 0.0

    x_centered = xs - np.mean(xs)
    denom = float(np.sum(np.square(x_centered)))
    if denom <= 1e-12:
        return 0.0
    y_centered = ys - np.mean(ys)
    return float(np.sum(x_centered * y_centered) / denom)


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
    return fval if np.isfinite(fval) else None


def extract_telemetry_window_features(
    records: Sequence[tuple[datetime, Mapping[str, Mapping[str, Any]]]],
    *,
    fallback_values: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Extract canonical numeric feature vector from a chronological window of telemetry ticks."""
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

    def _mean(vals: list[float], key: str, default: float = 0.0) -> float:
        return float(np.mean(vals)) if vals else float(fb.get(key, default))

    def _std(vals: list[float], key: str) -> float:
        return float(np.std(vals)) if len(vals) >= 2 else float(fb.get(key, 0.0))

    temp_rate = (
        compute_temperature_rate_of_change(temp_ts, temps)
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
