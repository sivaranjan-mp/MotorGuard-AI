#include "electrical_calc.h"

#include <cmath>

namespace motorguard {

MeasurementReading compute_ac_rms_measurement(
    const double* adc_volts,
    std::size_t count,
    const AcSensorConfig& cfg,
    const char* unit) {
    if (adc_volts == nullptr || count < 2U || cfg.scale_per_adc_vrms <= 0.0) {
        return MeasurementReading::fault(unit);
    }

    double sum = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        if (!std::isfinite(adc_volts[i])) {
            return MeasurementReading::fault(unit);
        }
        sum += adc_volts[i];
    }

    const double n = static_cast<double>(count);
    const double dc_mean = sum / n;
    if (dc_mean < cfg.min_dc_bias_v || dc_mean > cfg.max_dc_bias_v) {
        // DC bias outside healthy midpoint band indicates open wire or rail short.
        return MeasurementReading::fault(unit);
    }

    double sum_ac_sq = 0.0;
    for (std::size_t i = 0; i < count; ++i) {
        const double ac = adc_volts[i] - dc_mean;
        sum_ac_sq += ac * ac;
    }

    const double adc_vrms = std::sqrt(sum_ac_sq / n);
    double physical = adc_vrms * cfg.scale_per_adc_vrms;
    if (physical < cfg.noise_floor) {
        physical = 0.0;
    }

    return MeasurementReading::ok(physical, unit);
}

}  // namespace motorguard
