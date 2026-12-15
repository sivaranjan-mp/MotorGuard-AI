#include <ArduinoJson.h>
#include <cmath>
#include <cstdio>
#include <string>
#include <vector>
#include <unity.h>

#include "backoff.h"
#include "electrical_calc.h"
#include "plausibility.h"
#include "rpm_calc.h"
#include "telemetry_json.h"
#include "telemetry_types.h"
#include "vibration_features.h"

using namespace motorguard;

void setUp() {}
void tearDown() {}

void test_rpm_calculation_and_debounce() {
    RpmPulseFilter filter(2000U);  // 2 ms debounce
    TEST_ASSERT_TRUE(filter.record_pulse(10000ULL));
    TEST_ASSERT_FALSE(filter.record_pulse(11000ULL));  // 1 ms later -> bounced, rejected
    TEST_ASSERT_TRUE(filter.record_pulse(12500ULL));   // 2.5 ms later -> accepted
    TEST_ASSERT_EQUAL_UINT32(2U, filter.accepted_pulses());

    // 24 pulses over 1000 ms @ 1 PPR = 1440 RPM
    const MeasurementReading r1 = compute_rpm_reading(
        24U, 1000U, 1U, 20U, 2500U, MotorState::Running, true);
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(r1.status));
    TEST_ASSERT_TRUE(r1.has_value);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, 1440.0, r1.value);
    TEST_ASSERT_EQUAL_STRING("rpm", r1.unit);

    // 48 pulses over 1000 ms @ 2 PPR = 1440 RPM
    const MeasurementReading r2 = compute_rpm_reading(
        48U, 1000U, 2U, 15U, 2500U, MotorState::Running, true);
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(r2.status));
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, 1440.0, r2.value);
}

void test_rpm_timeout_reports_fault_when_running_and_zero_when_stopped() {
    const MeasurementReading running_timeout = compute_rpm_reading(
        0U, 1000U, 1U, 3000U, 2500U, MotorState::Running, true);
    TEST_ASSERT_EQUAL_INT(
        static_cast<int>(MeasurementStatus::Fault),
        static_cast<int>(running_timeout.status));
    TEST_ASSERT_FALSE(running_timeout.has_value);

    const MeasurementReading stopped_timeout = compute_rpm_reading(
        0U, 1000U, 1U, 3000U, 2500U, MotorState::Stopped, true);
    TEST_ASSERT_EQUAL_INT(
        static_cast<int>(MeasurementStatus::Ok),
        static_cast<int>(stopped_timeout.status));
    TEST_ASSERT_TRUE(stopped_timeout.has_value);
    TEST_ASSERT_DOUBLE_WITHIN(1e-9, 0.0, stopped_timeout.value);

    const MeasurementReading unknown_timeout = compute_rpm_reading(
        0U, 1000U, 1U, 3000U, 2500U, MotorState::Unknown, false);
    TEST_ASSERT_EQUAL_INT(
        static_cast<int>(MeasurementStatus::Missing),
        static_cast<int>(unknown_timeout.status));
    TEST_ASSERT_FALSE(unknown_timeout.has_value);
}

void test_vibration_pure_sine_matches_shared_contract_formulas() {
    constexpr std::size_t kN = 4000U;
    constexpr double kFs = 4000.0;
    constexpr double kAmp = 0.8;
    constexpr double kPi = 3.14159265358979323846;

    std::vector<double> samples(kN);
    for (std::size_t i = 0; i < kN; ++i) {
        samples[i] = kAmp * std::sin(2.0 * kPi * 25.0 * (static_cast<double>(i) / kFs));
    }

    const VibrationFeatures vf = compute_vibration_features(samples.data(), kN);
    TEST_ASSERT_TRUE(vf.valid);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, kAmp / std::sqrt(2.0), vf.rms_g);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, kAmp, vf.peak_g);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, std::sqrt(2.0), vf.crest_factor);
    TEST_ASSERT_DOUBLE_WITHIN(1e-4, 1.5, vf.kurtosis);
}

void test_mpu6050_gravity_removal_and_dominant_axis() {
    constexpr std::size_t kN = 1000U;
    constexpr double kFs = 1000.0;
    constexpr double kAmp = 0.4;
    constexpr double kPi = 3.14159265358979323846;

    std::vector<double> ax(kN);
    std::vector<double> ay(kN, 0.02);
    std::vector<double> az(kN, 1.0);  // 1g static gravity on Z axis
    std::vector<double> dyn(kN);

    for (std::size_t i = 0; i < kN; ++i) {
        ax[i] = 0.1 + kAmp * std::sin(2.0 * kPi * 25.0 * (static_cast<double>(i) / kFs));
    }

    TEST_ASSERT_TRUE(extract_dominant_dynamic_axis(ax.data(), ay.data(), az.data(), dyn.data(), kN));
    const VibrationFeatures vf = compute_vibration_features(dyn.data(), kN);
    TEST_ASSERT_TRUE(vf.valid);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, kAmp / std::sqrt(2.0), vf.rms_g);
    TEST_ASSERT_DOUBLE_WITHIN(1e-4, 1.5, vf.kurtosis);
}

void test_ac_electrical_rms_and_rail_fault_detection() {
    constexpr std::size_t kN = 200U;
    constexpr double kPi = 3.14159265358979323846;
    std::vector<double> adc(kN);
    // 230 Vrms equivalent when scale = 260.0 -> adc_vrms = 230 / 260 = 0.884615V -> peak = 1.25103V
    const double adc_peak = (230.0 / 260.0) * std::sqrt(2.0);
    for (std::size_t i = 0; i < kN; ++i) {
        adc[i] = 1.65 + adc_peak * std::sin(2.0 * kPi * 5.0 * (static_cast<double>(i) / kN));
    }

    const AcSensorConfig volt_cfg{260.0, 5.0, 0.3, 3.0};
    const MeasurementReading v = compute_ac_rms_measurement(adc.data(), kN, volt_cfg, "V");
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(v.status));
    TEST_ASSERT_DOUBLE_WITHIN(0.1, 230.0, v.value);

    // Disconnected sensor pulled to 0V -> DC bias fault
    std::vector<double> shorted_low(kN, 0.05);
    const MeasurementReading fault_v = compute_ac_rms_measurement(
        shorted_low.data(), kN, volt_cfg, "V");
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Fault), static_cast<int>(fault_v.status));
    TEST_ASSERT_FALSE(fault_v.has_value);
}

void test_plausibility_range_and_stuck_value_detector() {
    const MeasurementReading bad_temp = apply_range_plausibility(
        MeasurementReading::ok(320.0, "C"), TEMP_BOUNDS);
    TEST_ASSERT_EQUAL_INT(
        static_cast<int>(MeasurementStatus::Fault),
        static_cast<int>(bad_temp.status));
    TEST_ASSERT_FALSE(bad_temp.has_value);

    StuckValueDetector stuck(1e-3, 3U);
    const MeasurementReading r1 = stuck.update(MeasurementReading::ok(1440.0, "rpm"), true);
    const MeasurementReading r2 = stuck.update(MeasurementReading::ok(1440.0, "rpm"), true);
    const MeasurementReading r3 = stuck.update(MeasurementReading::ok(1440.0, "rpm"), true);
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(r1.status));
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(r2.status));
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Fault), static_cast<int>(r3.status));
    TEST_ASSERT_FALSE(r3.has_value);

    // When motor is stopped, steady 0 RPM is normal and not stuck
    const MeasurementReading stopped = stuck.update(MeasurementReading::ok(0.0, "rpm"), false);
    TEST_ASSERT_EQUAL_INT(static_cast<int>(MeasurementStatus::Ok), static_cast<int>(stopped.status));
}

void test_json_builder_matches_telemetry_contract() {
    char ts_buf[24] = {0};
    TEST_ASSERT_TRUE(format_iso8601_utc(2026, 12, 14, 14, 30, 5, ts_buf, sizeof(ts_buf)));
    TEST_ASSERT_EQUAL_STRING("2026-12-14T14:30:05Z", ts_buf);

    TelemetryPayloadData ok_payload;
    ok_payload.device_id = "MG-DEV-001";
    ok_payload.motor_profile_id = "MG-MOTOR-001";
    ok_payload.timestamp = ts_buf;
    ok_payload.state = MotorState::Running;
    ok_payload.firmware_version = "1.0.0";
    ok_payload.alarm_state = AlarmState::Normal;
    ok_payload.temperature_c = MeasurementReading::ok(46.0, "C");
    ok_payload.rpm = MeasurementReading::ok(1440.0, "rpm");
    ok_payload.voltage_v = MeasurementReading::ok(230.2, "V");
    ok_payload.current_a = MeasurementReading::ok(3.85, "A");
    ok_payload.vibration_rms_g = MeasurementReading::ok(0.14, "g");
    ok_payload.vibration_peak_g = MeasurementReading::ok(0.42, "g");
    ok_payload.vibration_crest_factor = MeasurementReading::ok(3.0, "");
    ok_payload.vibration_kurtosis = MeasurementReading::ok(2.9, "");

    const std::string ok_json = build_telemetry_json(ok_payload);
    std::printf("SCHEMA_JSON_SAMPLE_OK: %s\n", ok_json.c_str());

    JsonDocument parsed_ok;
    TEST_ASSERT_EQUAL_INT(DeserializationError::Ok, deserializeJson(parsed_ok, ok_json).code());
    TEST_ASSERT_EQUAL_STRING("1.0", parsed_ok["schema_version"]);
    TEST_ASSERT_EQUAL_STRING("MG-DEV-001", parsed_ok["device_id"]);
    TEST_ASSERT_EQUAL_STRING("ok", parsed_ok["measurements"]["temperature_c"]["status"]);
    TEST_ASSERT_DOUBLE_WITHIN(1e-6, 46.0, parsed_ok["measurements"]["temperature_c"]["value"]);

    // Sensor fault must serialize value as JSON null, never 0
    TelemetryPayloadData fault_payload = ok_payload;
    fault_payload.temperature_c = MeasurementReading::fault("C");
    fault_payload.current_a = MeasurementReading::missing("A");
    const std::string fault_json = build_telemetry_json(fault_payload);
    std::printf("SCHEMA_JSON_SAMPLE_FAULT: %s\n", fault_json.c_str());

    JsonDocument parsed_fault;
    TEST_ASSERT_EQUAL_INT(DeserializationError::Ok, deserializeJson(parsed_fault, fault_json).code());
    TEST_ASSERT_EQUAL_STRING("fault", parsed_fault["measurements"]["temperature_c"]["status"]);
    TEST_ASSERT_TRUE(parsed_fault["measurements"]["temperature_c"]["value"].isNull());
    TEST_ASSERT_EQUAL_STRING("missing", parsed_fault["measurements"]["current_a"]["status"]);
    TEST_ASSERT_TRUE(parsed_fault["measurements"]["current_a"]["value"].isNull());
}

void test_exponential_backoff() {
    TEST_ASSERT_EQUAL_UINT32(1000U, compute_backoff_ms(0U, 1000U, 30000U));
    TEST_ASSERT_EQUAL_UINT32(2000U, compute_backoff_ms(1U, 1000U, 30000U));
    TEST_ASSERT_EQUAL_UINT32(4000U, compute_backoff_ms(2U, 1000U, 30000U));
    TEST_ASSERT_EQUAL_UINT32(16000U, compute_backoff_ms(4U, 1000U, 30000U));
    TEST_ASSERT_EQUAL_UINT32(30000U, compute_backoff_ms(5U, 1000U, 30000U));
    TEST_ASSERT_EQUAL_UINT32(30000U, compute_backoff_ms(20U, 1000U, 30000U));
}

int main() {
    UNITY_BEGIN();
    RUN_TEST(test_rpm_calculation_and_debounce);
    RUN_TEST(test_rpm_timeout_reports_fault_when_running_and_zero_when_stopped);
    RUN_TEST(test_vibration_pure_sine_matches_shared_contract_formulas);
    RUN_TEST(test_mpu6050_gravity_removal_and_dominant_axis);
    RUN_TEST(test_ac_electrical_rms_and_rail_fault_detection);
    RUN_TEST(test_plausibility_range_and_stuck_value_detector);
    RUN_TEST(test_json_builder_matches_telemetry_contract);
    RUN_TEST(test_exponential_backoff);
    return UNITY_END();
}
