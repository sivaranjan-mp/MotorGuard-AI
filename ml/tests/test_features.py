"""Unit tests for shared time-domain vibration feature formulas."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.stats import kurtosis as scipy_kurtosis

from ml.features import (
    VibrationFeatures,
    compute_crest_factor,
    compute_kurtosis,
    compute_peak,
    compute_rms,
    extract_vibration_features,
)


def test_pure_sine_wave_exact_analytical_features() -> None:
    """Pure sine of amplitude A has RMS=A/sqrt(2), peak=A, CF=sqrt(2), kurtosis=1.5."""
    amplitude = 0.8
    sample_rate_hz = 4000
    duration_s = 1.0
    t = np.arange(0, int(sample_rate_hz * duration_s)) / sample_rate_hz
    # Exact integer number of cycles (25 Hz over 1.0 s) avoids spectral leakage in mean/RMS
    signal = amplitude * np.sin(2.0 * np.pi * 25.0 * t)

    features = extract_vibration_features(signal)
    assert isinstance(features, VibrationFeatures)
    assert features.rms_g == pytest.approx(amplitude / math.sqrt(2.0), rel=1e-6)
    assert features.peak_g == pytest.approx(amplitude, rel=1e-6)
    assert features.crest_factor == pytest.approx(math.sqrt(2.0), rel=1e-6)
    assert features.kurtosis == pytest.approx(1.5, rel=1e-4)

    assert compute_rms(signal) == pytest.approx(features.rms_g)
    assert compute_peak(signal) == pytest.approx(features.peak_g)
    assert compute_crest_factor(signal) == pytest.approx(features.crest_factor)
    assert compute_kurtosis(signal) == pytest.approx(features.kurtosis)


def test_gaussian_noise_kurtosis_matches_pearson_and_scipy() -> None:
    """Gaussian noise has Pearson kurtosis near 3.0 and matches scipy fisher=False."""
    rng = np.random.default_rng(12345)
    noise = rng.normal(0.0, 0.25, size=20000)

    features = extract_vibration_features(noise)
    expected_kurtosis = float(scipy_kurtosis(noise, fisher=False, bias=True))

    assert features.rms_g == pytest.approx(0.25, abs=0.01)
    assert features.kurtosis == pytest.approx(expected_kurtosis, rel=1e-9)
    assert 2.8 <= features.kurtosis <= 3.2


def test_impulsive_bursts_increase_rms_crest_factor_and_kurtosis() -> None:
    """Adding sharp impulsive bursts raises RMS, crest factor, and kurtosis."""
    rng = np.random.default_rng(7)
    t = np.arange(2000) / 2000.0
    baseline = 0.08 * np.sin(2.0 * np.pi * 24.0 * t) + rng.normal(0.0, 0.05, size=2000)

    impulsive = baseline.copy()
    for idx in range(100, 2000, 250):
        impulsive[idx : idx + 3] += np.array([1.2, -0.6, 0.25])

    base_feat = extract_vibration_features(baseline)
    imp_feat = extract_vibration_features(impulsive)

    assert imp_feat.rms_g > base_feat.rms_g
    assert imp_feat.peak_g > base_feat.peak_g
    assert imp_feat.crest_factor > base_feat.crest_factor
    assert imp_feat.kurtosis > base_feat.kurtosis
    assert imp_feat.kurtosis > 5.0


def test_zero_and_constant_signals() -> None:
    """Zero signal returns all 0.0; constant non-zero signal has CF=1.0, kurtosis=0.0."""
    zeros = [0.0, 0.0, 0.0, 0.0]
    zero_feat = extract_vibration_features(zeros)
    assert zero_feat == VibrationFeatures(rms_g=0.0, peak_g=0.0, crest_factor=0.0, kurtosis=0.0)
    assert compute_crest_factor(zeros) == 0.0
    assert compute_kurtosis(zeros) == 0.0

    const = [0.5, 0.5, 0.5, 0.5]
    const_feat = extract_vibration_features(const)
    assert const_feat.rms_g == pytest.approx(0.5)
    assert const_feat.peak_g == pytest.approx(0.5)
    assert const_feat.crest_factor == pytest.approx(1.0)
    assert const_feat.kurtosis == 0.0


@pytest.mark.parametrize(
    "bad_input",
    [
        [],
        [[1.0, 2.0]],
        [1.0, float("nan"), 2.0],
        [1.0, float("inf"), 2.0],
    ],
)
def test_invalid_signals_raise_value_error(bad_input: object) -> None:
    """Empty, multi-dimensional, or non-finite signals raise ValueError."""
    with pytest.raises(ValueError):
        extract_vibration_features(bad_input)  # type: ignore[arg-type]
