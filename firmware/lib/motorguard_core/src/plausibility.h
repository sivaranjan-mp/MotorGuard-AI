#pragma once

#include <cstdint>

#include "telemetry_types.h"

namespace motorguard {

struct RangeBounds {
    double min_val;
    double max_val;
};

// Range plausibility bounds matching backend rules engine.
constexpr RangeBounds TEMP_BOUNDS{-40.0, 250.0};
constexpr RangeBounds RPM_BOUNDS{0.0, 20000.0};
constexpr RangeBounds VOLTAGE_BOUNDS{0.0, 1000.0};
constexpr RangeBounds CURRENT_BOUNDS{0.0, 500.0};
constexpr RangeBounds VIB_RMS_BOUNDS{0.0, 50.0};
constexpr RangeBounds VIB_PEAK_BOUNDS{0.0, 200.0};
constexpr RangeBounds VIB_CF_BOUNDS{0.0, 100.0};
constexpr RangeBounds VIB_KURT_BOUNDS{0.0, 500.0};

MeasurementReading apply_range_plausibility(
    const MeasurementReading& reading,
    const RangeBounds& bounds);

class StuckValueDetector {
public:
    StuckValueDetector(double epsilon = 1e-4, uint32_t max_identical_samples = 15U);

    // Evaluate whether a sensor reading is stuck while the motor is running.
    // Returns MeasurementReading::fault(unit) if stuck count reaches threshold.
    MeasurementReading update(const MeasurementReading& reading, bool motor_running);

    uint32_t consecutive_identical() const { return consecutive_same_; }
    void reset();

private:
    double epsilon_;
    uint32_t max_identical_samples_;
    double last_value_ = 0.0;
    bool has_last_ = false;
    uint32_t consecutive_same_ = 0;
};

void apply_all_range_plausibility(TelemetryPayloadData& payload);

}  // namespace motorguard
