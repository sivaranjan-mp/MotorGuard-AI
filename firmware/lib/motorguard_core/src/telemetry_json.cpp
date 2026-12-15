#include "telemetry_json.h"

#include <ArduinoJson.h>
#include <cstdio>

namespace motorguard {

namespace {

void write_reading(JsonObject measurements, const char* key, const MeasurementReading& reading) {
    JsonObject obj = measurements[key].to<JsonObject>();
    if (reading.status == MeasurementStatus::Ok && reading.has_value && std::isfinite(reading.value)) {
        obj["value"] = reading.value;
        obj["unit"] = reading.unit;
        obj["status"] = "ok";
    } else {
        obj["value"] = nullptr;
        obj["unit"] = reading.unit;
        obj["status"] = (reading.status == MeasurementStatus::Fault) ? "fault" : "missing";
    }
}

}  // namespace

std::string build_telemetry_json(const TelemetryPayloadData& data) {
    JsonDocument doc;
    doc["schema_version"] = data.schema_version;
    doc["device_id"] = data.device_id;
    doc["motor_profile_id"] = data.motor_profile_id;
    doc["timestamp"] = data.timestamp;
    doc["state"] = motor_state_to_str(data.state);
    doc["firmware_version"] = data.firmware_version;
    doc["alarm_state"] = alarm_state_to_str(data.alarm_state);

    JsonObject measurements = doc["measurements"].to<JsonObject>();
    write_reading(measurements, "temperature_c", data.temperature_c);
    write_reading(measurements, "rpm", data.rpm);
    write_reading(measurements, "voltage_v", data.voltage_v);
    write_reading(measurements, "current_a", data.current_a);
    write_reading(measurements, "vibration_rms_g", data.vibration_rms_g);
    write_reading(measurements, "vibration_peak_g", data.vibration_peak_g);
    write_reading(measurements, "vibration_crest_factor", data.vibration_crest_factor);
    write_reading(measurements, "vibration_kurtosis", data.vibration_kurtosis);

    std::string output;
    serializeJson(doc, output);
    return output;
}

bool format_iso8601_utc(
    int year,
    int month,
    int day,
    int hour,
    int minute,
    int second,
    char* out_buf,
    std::size_t buf_size) {
    if (out_buf == nullptr || buf_size < 21U) {
        return false;
    }
    const int written = std::snprintf(
        out_buf,
        buf_size,
        "%04d-%02d-%02dT%02d:%02d:%02dZ",
        year,
        month,
        day,
        hour,
        minute,
        second);
    return written == 20;
}

}  // namespace motorguard
