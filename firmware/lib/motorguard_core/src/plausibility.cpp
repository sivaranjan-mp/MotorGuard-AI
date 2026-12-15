#include "plausibility.h"

#include <cmath>

namespace motorguard {

MeasurementReading apply_range_plausibility(
    const MeasurementReading& reading,
    const RangeBounds& bounds) {
    if (reading.status != MeasurementStatus::Ok || !reading.has_value) {
        return reading;
    }
    if (!std::isfinite(reading.value) ||
        reading.value < bounds.min_val ||
        reading.value > bounds.max_val) {
        return MeasurementReading::fault(reading.unit);
    }
    return reading;
}

StuckValueDetector::StuckValueDetector(double epsilon, uint32_t max_identical_samples)
    : epsilon_(epsilon),
      max_identical_samples_(max_identical_samples == 0U ? 1U : max_identical_samples) {}

MeasurementReading StuckValueDetector::update(
    const MeasurementReading& reading,
    bool motor_running) {
    if (reading.status != MeasurementStatus::Ok || !reading.has_value) {
        reset();
        return reading;
    }
    if (!motor_running) {
        reset();
        return reading;
    }

    if (!has_last_) {
        has_last_ = true;
        last_value_ = reading.value;
        consecutive_same_ = 1;
        return reading;
    }

    if (std::fabs(reading.value - last_value_) <= epsilon_) {
        ++consecutive_same_;
    } else {
        last_value_ = reading.value;
        consecutive_same_ = 1;
    }

    if (consecutive_same_ >= max_identical_samples_) {
        return MeasurementReading::fault(reading.unit);
    }
    return reading;
}

void StuckValueDetector::reset() {
    has_last_ = false;
    last_value_ = 0.0;
    consecutive_same_ = 0;
}

void apply_all_range_plausibility(TelemetryPayloadData& payload) {
    payload.temperature_c = apply_range_plausibility(payload.temperature_c, TEMP_BOUNDS);
    payload.rpm = apply_range_plausibility(payload.rpm, RPM_BOUNDS);
    payload.voltage_v = apply_range_plausibility(payload.voltage_v, VOLTAGE_BOUNDS);
    payload.current_a = apply_range_plausibility(payload.current_a, CURRENT_BOUNDS);
    payload.vibration_rms_g = apply_range_plausibility(payload.vibration_rms_g, VIB_RMS_BOUNDS);
    payload.vibration_peak_g = apply_range_plausibility(payload.vibration_peak_g, VIB_PEAK_BOUNDS);
    payload.vibration_crest_factor =
        apply_range_plausibility(payload.vibration_crest_factor, VIB_CF_BOUNDS);
    payload.vibration_kurtosis =
        apply_range_plausibility(payload.vibration_kurtosis, VIB_KURT_BOUNDS);
}

}  // namespace motorguard
