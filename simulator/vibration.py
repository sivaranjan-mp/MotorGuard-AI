"""Synthetic accelerometer signal generation processed through shared ML formulas."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from simulator.contract import VibrationFeatures, extract_vibration_features


def synthesize_acceleration_signal(
    rng: np.random.Generator,
    *,
    rpm: float,
    load_factor: float = 0.85,
    wear_severity: float = 0.0,
    unbalance_factor: float = 0.0,
    sample_rate_hz: float = 2000.0,
    duration_s: float = 1.0,
) -> npt.NDArray[np.float64]:
    """Generate a synthetic 1D vibration acceleration signal (g).

    Combines shaft-frequency sinusoid (+ 2x harmonic), broadband Gaussian noise,
    and optional periodic decaying impulsive bursts representing bearing spalling.
    """
    num_samples = max(64, round(sample_rate_hz * duration_s))
    t = np.arange(num_samples, dtype=np.float64) / sample_rate_hz

    shaft_hz = max(rpm / 60.0, 1.0)
    phase_1 = float(rng.uniform(0.0, 2.0 * np.pi))
    phase_2 = float(rng.uniform(0.0, 2.0 * np.pi))

    wear = float(np.clip(wear_severity, 0.0, 1.0))
    sine_amp = (0.12 + 0.03 * load_factor) * (1.0 + 1.0 * wear + 0.8 * unbalance_factor)
    harmonic_amp = 0.22 * sine_amp

    signal = sine_amp * np.sin(2.0 * np.pi * shaft_hz * t + phase_1)
    signal += harmonic_amp * np.sin(4.0 * np.pi * shaft_hz * t + phase_2)

    noise_std = (0.055 + 0.015 * load_factor) + 0.20 * wear + 0.05 * unbalance_factor
    signal += rng.normal(0.0, noise_std, size=num_samples)

    if wear > 0.02:
        # Sparse periodic decaying impacts (e.g. outer-race spall hits every ~1.8 shaft revs)
        impact_rate_hz = max(4.0, 0.55 * shaft_hz)
        period_samples = max(25, round(sample_rate_hz / impact_rate_hz))
        offset = int(rng.integers(0, min(period_samples, num_samples)))
        decay_tau = 0.0018  # sharp ~3.6-sample exponential decay at 2 kHz
        burst_len = min(20, num_samples)
        tau = np.arange(burst_len, dtype=np.float64) / sample_rate_hz
        burst_envelope = np.exp(-tau / decay_tau) * np.cos(2.0 * np.pi * 420.0 * tau)
        impulse_amp = 3.8 * (wear**1.35)

        for center in range(offset, num_samples, period_samples):
            jitter = int(rng.integers(-2, 3))
            start = max(0, center + jitter)
            end = min(num_samples, start + burst_len)
            length = end - start
            if length > 0:
                amp_var = impulse_amp * float(rng.uniform(0.85, 1.15))
                signal[start:end] += amp_var * burst_envelope[:length]

    return signal


def simulate_vibration_features(
    rng: np.random.Generator,
    *,
    rpm: float,
    load_factor: float = 0.85,
    wear_severity: float = 0.0,
    unbalance_factor: float = 0.0,
    sample_rate_hz: float = 2000.0,
    duration_s: float = 1.0,
) -> VibrationFeatures:
    """Synthesize acceleration samples and extract features via the shared ML function."""
    signal = synthesize_acceleration_signal(
        rng,
        rpm=rpm,
        load_factor=load_factor,
        wear_severity=wear_severity,
        unbalance_factor=unbalance_factor,
        sample_rate_hz=sample_rate_hz,
        duration_s=duration_s,
    )
    return extract_vibration_features(signal)
