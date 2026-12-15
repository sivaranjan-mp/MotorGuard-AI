#pragma once

#include <cstddef>
#include <string>

#include "telemetry_types.h"

namespace motorguard {

// Serialize TelemetryPayloadData into JSON matching contracts/telemetry.schema.json (v1.0).
std::string build_telemetry_json(const TelemetryPayloadData& data);

// Format UTC calendar fields into `YYYY-MM-DDTHH:MM:SSZ`.
bool format_iso8601_utc(
    int year,
    int month,
    int day,
    int hour,
    int minute,
    int second,
    char* out_buf,
    std::size_t buf_size);

}  // namespace motorguard
