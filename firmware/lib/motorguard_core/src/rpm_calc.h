#pragma once

#include <cstdint>

#include "telemetry_types.h"

namespace motorguard {

class RpmPulseFilter {
public:
    explicit RpmPulseFilter(uint32_t min_interval_us = 2000U);

    // Returns true if pulse is accepted (passed debounce interval).
    bool record_pulse(uint64_t now_us);

    uint32_t accepted_pulses() const { return accepted_count_; }
    uint64_t last_accepted_us() const { return last_accepted_us_; }
    bool has_received_pulse() const { return has_pulse_; }

    void reset_window_count() { accepted_count_ = 0; }
    void reset_all();

private:
    uint32_t min_interval_us_;
    uint32_t accepted_count_ = 0;
    uint64_t last_accepted_us_ = 0;
    bool has_pulse_ = false;
};

// Compute RPM reading with debounce count, pulses-per-revolution, and running timeout fault check.
MeasurementReading compute_rpm_reading(
    uint32_t pulse_count,
    uint32_t elapsed_ms,
    uint32_t pulses_per_rev,
    uint32_t ms_since_last_pulse,
    uint32_t timeout_ms,
    MotorState motor_state,
    bool ever_saw_pulse = true);

}  // namespace motorguard
