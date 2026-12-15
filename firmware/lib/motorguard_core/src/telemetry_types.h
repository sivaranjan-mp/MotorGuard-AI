#pragma once

#include <cmath>
#include <cstdint>

namespace motorguard {

enum class MotorState {
    Running,
    Stopped,
    Starting,
    Tripped,
    Unknown
};

enum class AlarmState {
    Normal,
    Warning,
    Critical
};

enum class MeasurementStatus {
    Ok,
    Fault,
    Missing
};

inline const char* motor_state_to_str(MotorState state) {
    switch (state) {
        case MotorState::Running:
            return "running";
        case MotorState::Stopped:
            return "stopped";
        case MotorState::Starting:
            return "starting";
        case MotorState::Tripped:
            return "tripped";
        case MotorState::Unknown:
        default:
            return "unknown";
    }
}

inline const char* alarm_state_to_str(AlarmState alarm) {
    switch (alarm) {
        case AlarmState::Normal:
            return "normal";
        case AlarmState::Warning:
            return "warning";
        case AlarmState::Critical:
            return "critical";
        default:
            return "normal";
    }
}

inline const char* measurement_status_to_str(MeasurementStatus status) {
    switch (status) {
        case MeasurementStatus::Ok:
            return "ok";
        case MeasurementStatus::Fault:
            return "fault";
        case MeasurementStatus::Missing:
        default:
            return "missing";
    }
}

struct MeasurementReading {
    double value = 0.0;
    bool has_value = false;
    const char* unit = "";
    MeasurementStatus status = MeasurementStatus::Missing;

    static MeasurementReading ok(double val, const char* unit_str) {
        if (!std::isfinite(val)) {
            return fault(unit_str);
        }
        MeasurementReading r;
        r.value = val;
        r.has_value = true;
        r.unit = unit_str;
        r.status = MeasurementStatus::Ok;
        return r;
    }

    static MeasurementReading fault(const char* unit_str) {
        MeasurementReading r;
        r.value = 0.0;
        r.has_value = false;
        r.unit = unit_str;
        r.status = MeasurementStatus::Fault;
        return r;
    }

    static MeasurementReading missing(const char* unit_str) {
        MeasurementReading r;
        r.value = 0.0;
        r.has_value = false;
        r.unit = unit_str;
        r.status = MeasurementStatus::Missing;
        return r;
    }
};

struct TelemetryPayloadData {
    const char* schema_version = "1.0";
    const char* device_id = "MG-DEV-001";
    const char* motor_profile_id = "MG-MOTOR-001";
    const char* timestamp = "1970-01-01T00:00:00Z";
    MotorState state = MotorState::Unknown;
    const char* firmware_version = "1.0.0";
    AlarmState alarm_state = AlarmState::Normal;

    MeasurementReading temperature_c = MeasurementReading::missing("C");
    MeasurementReading rpm = MeasurementReading::missing("rpm");
    MeasurementReading voltage_v = MeasurementReading::missing("V");
    MeasurementReading current_a = MeasurementReading::missing("A");
    MeasurementReading vibration_rms_g = MeasurementReading::missing("g");
    MeasurementReading vibration_peak_g = MeasurementReading::missing("g");
    MeasurementReading vibration_crest_factor = MeasurementReading::missing("");
    MeasurementReading vibration_kurtosis = MeasurementReading::missing("");
};

}  // namespace motorguard
