#include "rpm_calc.h"

namespace motorguard {

RpmPulseFilter::RpmPulseFilter(uint32_t min_interval_us)
    : min_interval_us_(min_interval_us) {}

bool RpmPulseFilter::record_pulse(uint64_t now_us) {
    if (!has_pulse_) {
        has_pulse_ = true;
        last_accepted_us_ = now_us;
        ++accepted_count_;
        return true;
    }
    if (now_us < last_accepted_us_) {
        return false;
    }
    if ((now_us - last_accepted_us_) < static_cast<uint64_t>(min_interval_us_)) {
        return false;
    }
    last_accepted_us_ = now_us;
    ++accepted_count_;
    return true;
}

void RpmPulseFilter::reset_all() {
    accepted_count_ = 0;
    last_accepted_us_ = 0;
    has_pulse_ = false;
}

MeasurementReading compute_rpm_reading(
    uint32_t pulse_count,
    uint32_t elapsed_ms,
    uint32_t pulses_per_rev,
    uint32_t ms_since_last_pulse,
    uint32_t timeout_ms,
    MotorState motor_state,
    bool ever_saw_pulse) {
    if (pulses_per_rev == 0U || elapsed_ms == 0U) {
        return MeasurementReading::fault("rpm");
    }

    if (pulse_count == 0U && (!ever_saw_pulse || ms_since_last_pulse >= timeout_ms)) {
        if (motor_state == MotorState::Running) {
            // Pulses stopped while motor is reported/detected as running -> RPM sensor fault.
            return MeasurementReading::fault("rpm");
        }
        if (motor_state == MotorState::Stopped) {
            return MeasurementReading::ok(0.0, "rpm");
        }
        return MeasurementReading::missing("rpm");
    }

    if (ms_since_last_pulse >= timeout_ms && motor_state == MotorState::Running) {
        return MeasurementReading::fault("rpm");
    }

    const double revolutions = static_cast<double>(pulse_count) / static_cast<double>(pulses_per_rev);
    const double minutes = static_cast<double>(elapsed_ms) / 60000.0;
    const double rpm = revolutions / minutes;
    return MeasurementReading::ok(rpm, "rpm");
}

}  // namespace motorguard
