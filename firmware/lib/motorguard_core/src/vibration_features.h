#pragma once

#include <cstddef>

namespace motorguard {

struct VibrationFeatures {
    double rms_g = 0.0;
    double peak_g = 0.0;
    double crest_factor = 0.0;
    double kurtosis = 0.0;
    bool valid = false;
};

// Compute RMS, zero-to-peak, crest factor, and Pearson kurtosis matching ml/features.py.
VibrationFeatures compute_vibration_features(const double* samples, std::size_t count);

// Remove per-axis static gravity/DC mean from 3-axis MPU6050 readings and extract the
// highest-variance dynamic axis into `out_samples` (preserving zero-mean waveform shape).
bool extract_dominant_dynamic_axis(
    const double* ax,
    const double* ay,
    const double* az,
    double* out_samples,
    std::size_t count);

}  // namespace motorguard
