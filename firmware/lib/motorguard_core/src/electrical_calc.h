#pragma once

#include <cstddef>

#include "telemetry_types.h"

namespace motorguard {

struct AcSensorConfig {
    double scale_per_adc_vrms = 1.0;
    double noise_floor = 0.0;
    double min_dc_bias_v = 0.3;
    double max_dc_bias_v = 3.0;

    constexpr AcSensorConfig() = default;
    constexpr AcSensorConfig(double scale, double floor, double min_bias, double max_bias)
        : scale_per_adc_vrms(scale),
          noise_floor(floor),
          min_dc_bias_v(min_bias),
          max_dc_bias_v(max_bias) {}
};

// Compute AC RMS physical measurement from conditioned 0..3.3V ADC samples.
// Detects disconnected/shorted sensor via DC bias rail bounds.
MeasurementReading compute_ac_rms_measurement(
    const double* adc_volts,
    std::size_t count,
    const AcSensorConfig& cfg,
    const char* unit);

}  // namespace motorguard
