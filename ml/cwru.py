"""Optional loader for local Case Western Reserve University (CWRU) bearing .mat files.

Never downloads from the internet and never fabricates CWRU data automatically.
If the user-supplied local path is missing or empty, returns available=False cleanly.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from scipy.io import loadmat

from ml.features import (
    VibrationFeatures,
    compute_band_energies,
    compute_dominant_frequency,
    compute_fft_spectrum,
    extract_vibration_features,
)


@dataclass(frozen=True, slots=True)
class CwruSample:
    """Extracted vibration waveform and features from one local CWRU .mat file."""

    file_name: str
    channel_key: str
    sample_rate_hz: float
    time_features: VibrationFeatures
    dominant_freq_hz: float
    band_energies: dict[str, float]


@dataclass(frozen=True, slots=True)
class CwruLoadResult:
    """Result of scanning a local CWRU bearing dataset directory."""

    available: bool
    message: str
    samples: list[CwruSample]


def _extract_1d_vibration_channel(
    mat_dict: dict[str, Any],
) -> tuple[str, npt.NDArray[np.float64]] | None:
    preferred_suffixes = ("_DE_time", "_FE_time", "_BA_time")
    for suffix in preferred_suffixes:
        for key, value in mat_dict.items():
            if key.endswith(suffix) and isinstance(value, np.ndarray):
                arr = np.asarray(value, dtype=np.float64).ravel()
                if arr.size >= 64 and np.all(np.isfinite(arr)):
                    return key, arr
    return None


def load_cwru_dataset(
    local_path: Path | None,
    *,
    sample_rate_hz: float = 12000.0,
) -> CwruLoadResult:
    """Load local CWRU .mat files if present; otherwise skip with a clear message."""
    if local_path is None:
        return CwruLoadResult(
            available=False,
            message="No local CWRU dataset path provided; skipping CWRU loader.",
            samples=[],
        )

    if not local_path.exists():
        return CwruLoadResult(
            available=False,
            message=f"CWRU dataset path not found at '{local_path}'; skipping without fabrication.",
            samples=[],
        )

    mat_files = (
        [local_path]
        if local_path.is_file() and local_path.suffix.lower() == ".mat"
        else sorted(local_path.rglob("*.mat"))
    )
    if not mat_files:
        return CwruLoadResult(
            available=False,
            message=f"No .mat files found under '{local_path}'; skipping CWRU loader.",
            samples=[],
        )

    samples: list[CwruSample] = []
    for mat_file in mat_files:
        raw_mat = loadmat(str(mat_file))
        extracted = _extract_1d_vibration_channel(raw_mat)
        if extracted is None:
            continue
        channel_key, signal = extracted
        time_feats = extract_vibration_features(signal)
        spectrum = compute_fft_spectrum(signal, sample_rate_hz)
        dom_freq = compute_dominant_frequency(
            spectrum.frequencies_hz,
            spectrum.magnitudes,
            min_freq_hz=1.0,
        )
        bands = compute_band_energies(spectrum.frequencies_hz, spectrum.magnitudes)
        samples.append(
            CwruSample(
                file_name=mat_file.name,
                channel_key=channel_key,
                sample_rate_hz=sample_rate_hz,
                time_features=time_feats,
                dominant_freq_hz=dom_freq,
                band_energies=bands,
            )
        )

    if not samples:
        return CwruLoadResult(
            available=False,
            message=f"No valid CWRU vibration channels found in '{local_path}'; skipping.",
            samples=[],
        )

    return CwruLoadResult(
        available=True,
        message=f"Loaded {len(samples)} CWRU vibration sample(s) from '{local_path}'.",
        samples=samples,
    )
