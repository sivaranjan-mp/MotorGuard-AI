"""Shared time-domain vibration feature formulas for ML and the motor simulator."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

SignalInput = Sequence[float] | npt.NDArray[np.floating[Any]] | npt.NDArray[np.integer[Any]]


@dataclass(frozen=True, slots=True)
class VibrationFeatures:
    """Time-domain vibration features matching the telemetry contract channels."""

    rms_g: float
    peak_g: float
    crest_factor: float
    kurtosis: float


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
