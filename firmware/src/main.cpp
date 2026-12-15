#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <esp_idf_version.h>
#include <esp_task_wdt.h>
#include <time.h>

#include "backoff.h"
#include "drivers/sensors.h"
#include "pins.h"
#include "plausibility.h"
#include "telemetry_json.h"
#include "telemetry_types.h"

#include "app_config.h"

namespace {

WiFiClient g_wifi_client;
PubSubClient g_mqtt_client(g_wifi_client);

motorguard::drivers::Dht11TemperatureDriver g_temp_driver(
    PIN_DHT11_DATA,
    DHT_MIN_READ_INTERVAL_MS);
motorguard::drivers::Mpu6050VibrationDriver g_vib_driver(
    PIN_I2C_SDA,
    PIN_I2C_SCL,
    MPU6050_SAMPLE_RATE_HZ);
motorguard::drivers::HallRpmDriver g_rpm_driver(
    PIN_RPM_HALL_SENSOR,
    RPM_PULSES_PER_REV,
    RPM_DEBOUNCE_US,
    RPM_TIMEOUT_MS);
motorguard::drivers::AdcAcSensorDriver g_volt_driver(
    PIN_ZMPT101B_ADC,
    ENABLE_ZMPT101B,
    motorguard::AcSensorConfig{ZMPT101B_CALIBRATION_VRMS_PER_ADC_VRMS, ZMPT101B_NOISE_FLOOR_V, 0.3, 3.0},
    "V");
motorguard::drivers::AdcAcSensorDriver g_curr_driver(
    PIN_ACS712_ADC,
    ENABLE_ACS712,
    motorguard::AcSensorConfig{ACS712_AMPS_PER_ADC_VRMS, ACS712_NOISE_FLOOR_A, 0.3, 3.0},
    "A");

motorguard::StuckValueDetector g_rpm_stuck_detector(1e-3, 15U);

uint32_t g_wifi_attempts = 0;
uint32_t g_next_wifi_retry_ms = 0;
uint32_t g_mqtt_attempts = 0;
uint32_t g_next_mqtt_retry_ms = 0;
uint32_t g_last_publish_ms = 0;
bool g_ntp_configured = false;

constexpr uint32_t kReconnectMinMs = 1000UL;
constexpr uint32_t kReconnectMaxMs = 30000UL;

String telemetry_topic() {
    return String("motorguard/v1/") + DEVICE_ID + "/telemetry";
}

String status_topic() {
    return String("motorguard/v1/") + DEVICE_ID + "/status";
}

void init_watchdog() {
#if ESP_IDF_VERSION_MAJOR >= 5
    esp_task_wdt_config_t wdt_cfg = {
        .timeout_ms = WATCHDOG_TIMEOUT_S * 1000U,
        .idle_core_mask = 0,
        .trigger_panic = true,
    };
    esp_task_wdt_init(&wdt_cfg);
#else
    esp_task_wdt_init(WATCHDOG_TIMEOUT_S, true);
#endif
    esp_task_wdt_add(nullptr);
}

void ensure_wifi_connected(uint32_t now_ms) {
    if (WiFi.status() == WL_CONNECTED) {
        g_wifi_attempts = 0;
        if (!g_ntp_configured) {
            configTime(0, 0, NTP_SERVER_PRIMARY, NTP_SERVER_SECONDARY);
            g_ntp_configured = true;
        }
        return;
    }

    if (now_ms < g_next_wifi_retry_ms) {
        return;
    }

    const uint32_t backoff = motorguard::compute_backoff_ms(
        g_wifi_attempts,
        kReconnectMinMs,
        kReconnectMaxMs);
    g_next_wifi_retry_ms = now_ms + backoff;
    ++g_wifi_attempts;

    Serial.printf("[WIFI] Reconnecting (attempt %lu, next backoff %lu ms)\n",
                  static_cast<unsigned long>(g_wifi_attempts),
                  static_cast<unsigned long>(backoff));
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

void ensure_mqtt_connected(uint32_t now_ms) {
    if (WiFi.status() != WL_CONNECTED) {
        return;
    }
    if (g_mqtt_client.connected()) {
        g_mqtt_attempts = 0;
        g_mqtt_client.loop();
        return;
    }
    if (now_ms < g_next_mqtt_retry_ms) {
        return;
    }

    const uint32_t backoff = motorguard::compute_backoff_ms(
        g_mqtt_attempts,
        kReconnectMinMs,
        kReconnectMaxMs);
    g_next_mqtt_retry_ms = now_ms + backoff;
    ++g_mqtt_attempts;

    const String lwt_topic = status_topic();
    const String client_id = String("motorguard-") + DEVICE_ID;
    Serial.printf("[MQTT] Connecting to %s:%d (attempt %lu)\n",
                  MQTT_BROKER_HOST,
                  MQTT_BROKER_PORT,
                  static_cast<unsigned long>(g_mqtt_attempts));

    // Advisory-only publisher: Last Will "offline" retained on status topic, NO subscriptions.
    if (g_mqtt_client.connect(
            client_id.c_str(),
            MQTT_USERNAME,
            MQTT_PASSWORD,
            lwt_topic.c_str(),
            1,
            true,
            "offline")) {
        g_mqtt_client.publish(lwt_topic.c_str(), "online", true);
        g_mqtt_attempts = 0;
        Serial.println("[MQTT] Connected; published retained 'online' status");
    } else {
        Serial.printf("[MQTT] Connect failed rc=%d; retry in %lu ms\n",
                      g_mqtt_client.state(),
                      static_cast<unsigned long>(backoff));
    }
}

bool read_utc_timestamp(char* buf, std::size_t buf_size) {
    time_t now_sec = 0;
    time(&now_sec);
    struct tm utc_tm{};
    if (gmtime_r(&now_sec, &utc_tm) == nullptr || (utc_tm.tm_year + 1900) < 2024) {
        return false;
    }
    return motorguard::format_iso8601_utc(
        utc_tm.tm_year + 1900,
        utc_tm.tm_mon + 1,
        utc_tm.tm_mday,
        utc_tm.tm_hour,
        utc_tm.tm_min,
        utc_tm.tm_sec,
        buf,
        buf_size);
}

motorguard::MotorState infer_motor_state(const motorguard::MeasurementReading& current_a) {
    if (current_a.status == motorguard::MeasurementStatus::Ok && current_a.has_value) {
        return (current_a.value >= RUNNING_CURRENT_THRESHOLD_A)
                   ? motorguard::MotorState::Running
                   : motorguard::MotorState::Stopped;
    }
    return motorguard::MotorState::Unknown;
}

}  // namespace

void setup() {
    Serial.begin(115200);
    Serial.println("[BOOT] MotorGuard AI ESP32 advisory monitor starting (no relay/control GPIO)");

    init_watchdog();

    g_temp_driver.begin();
    if (!g_vib_driver.begin()) {
        Serial.println("[SENSOR] MPU6050 not detected at boot; continuing with fault status");
    }
    g_rpm_driver.begin();
    g_volt_driver.begin();
    g_curr_driver.begin();

    g_mqtt_client.setServer(MQTT_BROKER_HOST, MQTT_BROKER_PORT);
    g_mqtt_client.setBufferSize(1024);

    ensure_wifi_connected(millis());
    g_last_publish_ms = millis();
}

void loop() {
    esp_task_wdt_reset();
    const uint32_t now_ms = millis();

    ensure_wifi_connected(now_ms);
    ensure_mqtt_connected(now_ms);

    if ((now_ms - g_last_publish_ms) < PUBLISH_INTERVAL_MS) {
        delay(20);
        return;
    }
    g_last_publish_ms = now_ms;

    motorguard::TelemetryPayloadData payload;
    payload.device_id = DEVICE_ID;
    payload.motor_profile_id = MOTOR_PROFILE_ID;
    payload.firmware_version = FIRMWARE_VERSION;
    payload.alarm_state = motorguard::AlarmState::Normal;

    // 1. Electrical sensors (isolated low-voltage modules)
    payload.voltage_v = g_volt_driver.read_rms();
    payload.current_a = g_curr_driver.read_rms();
    payload.state = infer_motor_state(payload.current_a);

    // 2. Temperature (DHT11)
    payload.temperature_c = g_temp_driver.read(now_ms);

    // 3. RPM (A3144 Hall sensor with debounce & running timeout)
    payload.rpm = g_rpm_driver.read_window(now_ms, payload.state);
    payload.rpm = g_rpm_stuck_detector.update(
        payload.rpm,
        payload.state == motorguard::MotorState::Running);

    // 4. Vibration (MPU6050 dynamic axis)
    const motorguard::VibrationFeatures vib = g_vib_driver.sample_window();
    if (vib.valid) {
        payload.vibration_rms_g = motorguard::MeasurementReading::ok(vib.rms_g, "g");
        payload.vibration_peak_g = motorguard::MeasurementReading::ok(vib.peak_g, "g");
        payload.vibration_crest_factor =
            motorguard::MeasurementReading::ok(vib.crest_factor, "");
        payload.vibration_kurtosis = motorguard::MeasurementReading::ok(vib.kurtosis, "");
    } else {
        payload.vibration_rms_g = motorguard::MeasurementReading::fault("g");
        payload.vibration_peak_g = motorguard::MeasurementReading::fault("g");
        payload.vibration_crest_factor = motorguard::MeasurementReading::fault("");
        payload.vibration_kurtosis = motorguard::MeasurementReading::fault("");
    }

    // 5. Range plausibility checks
    motorguard::apply_all_range_plausibility(payload);

    // 6. Timestamp from NTP
    char ts_buf[24] = {0};
    const bool has_ntp_time = read_utc_timestamp(ts_buf, sizeof(ts_buf));
    payload.timestamp = has_ntp_time ? ts_buf : "1970-01-01T00:00:00Z";

    const std::string json_payload = motorguard::build_telemetry_json(payload);
    Serial.println(json_payload.c_str());

    if (!has_ntp_time) {
        Serial.println("[TIME] Waiting for NTP UTC sync; logged locally, skipping MQTT publish");
        return;
    }

    if (g_mqtt_client.connected()) {
        const String topic = telemetry_topic();
        if (!g_mqtt_client.publish(topic.c_str(), json_payload.c_str())) {
            Serial.println("[MQTT] Telemetry publish failed; continuing local loop");
        }
    } else {
        Serial.println("[MQTT] Offline; telemetry logged locally");
    }
}
