#include "vibration_features.h"

#include <cmath>

namespace motorguard {

VibrationFeatures compute_vibration_features(const double* samples, std::size_t count) {
    VibrationFeatures out;
    if (samples == nullptr || count == 0U) {
        return out;
    }

    double sum = 0.0;
    double sum_sq = 0.0;
    double peak = 0.0;

    for (std::size_t i = 0; i < count; ++i) {
        const double x = samples[i];
        if (!std::isfinite(x)) {
            return out;
        }
        sum += x;
        sum_sq += x * x;
        const double abs_x = std::fabs(x);
        if (abs_x > peak) {
            peak = abs_x;
        }
    }

    const double n = static_cast<double>(count);
    const double mean = sum / n;
    const double rms = std::sqrt(sum_sq / n);
    const double crest_factor = (rms > 0.0) ? (peak / rms) : 0.0;

    double sum_d2 = 0.0;
    double sum_d4 = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        const double d = samples[i] - mean;
        const double d2 = d * d;
        sum_d2 += d2;
        sum_d4 += d2 * d2;
    }

    const double variance = sum_d2 / n;
    const double kurtosis = (variance > 0.0) ? ((sum_d4 / n) / (variance * variance)) : 0.0;

    out.rms_g = rms;
    out.peak_g = peak;
    out.crest_factor = crest_factor;
    out.kurtosis = kurtosis;
    out.valid = true;
    return out;
}

bool extract_dominant_dynamic_axis(
    const double* ax,
    const double* ay,
    const double* az,
    double* out_samples,
    std::size_t count) {
    if (ax == nullptr || ay == nullptr || az == nullptr || out_samples == nullptr || count == 0U) {
        return false;
    }

    const double* axes[3] = {ax, ay, az};
    double means[3] = {0.0, 0.0, 0.0};
    double vars[3] = {0.0, 0.0, 0.0};
    const double n = static_cast<double>(count);

    for (int a = 0; a < 3; ++a) {
        double sum = 0.0;
        for (std::size_t i = 0; i < count; ++i) {
            if (!std::isfinite(axes[a][i])) {
                return false;
            }
            sum += axes[a][i];
        }
        means[a] = sum / n;

        double sum_sq = 0.0;
        for (std::size_t i = 0; i < count; ++i) {
            const double d = axes[a][i] - means[a];
            sum_sq += d * d;
        }
        vars[a] = sum_sq / n;
    }

    int best_axis = 0;
    if (vars[1] > vars[best_axis]) {
        best_axis = 1;
    }
    if (vars[2] > vars[best_axis]) {
        best_axis = 2;
    }

    for (std::size_t i = 0; i < count; ++i) {
        out_samples[i] = axes[best_axis][i] - means[best_axis];
    }
    return true;
}

}  // namespace motorguard
