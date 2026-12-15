#pragma once

// Copy this file to firmware/include/config.h and fill in local credentials.
// NEVER commit firmware/include/config.h to version control.

// Wi-Fi credentials
#define WIFI_SSID "REPLACE_WITH_WIFI_SSID"
#define WIFI_PASSWORD "REPLACE_WITH_WIFI_PASSWORD"

// MQTT broker settings (use Mosquitto device user credentials from .env)
#define MQTT_BROKER_HOST "192.168.1.100"
#define MQTT_BROKER_PORT 1883
#define MQTT_USERNAME "motorguard_device_dev"
#define MQTT_PASSWORD "REPLACE_WITH_MQTT_DEVICE_PASSWORD"

// Device & motor profile identity (must match backend contract patterns)
#define DEVICE_ID "MG-DEV-001"
#define MOTOR_PROFILE_ID "MG-MOTOR-001"
#define FIRMWARE_VERSION "1.0.0"

// NTP time servers (UTC)
#define NTP_SERVER_PRIMARY "pool.ntp.org"
#define NTP_SERVER_SECONDARY "time.nist.gov"

// Sampling & publishing intervals
#define PUBLISH_INTERVAL_MS 1000UL
#define MPU6050_SAMPLE_RATE_HZ 200U
#define VIBRATION_WINDOW_SAMPLES 200U
#define DHT_MIN_READ_INTERVAL_MS 2000UL

// A3144 Hall Effect RPM sensor parameters
#define RPM_PULSES_PER_REV 1U
#define RPM_DEBOUNCE_US 2000UL
#define RPM_TIMEOUT_MS 2500UL
#define RUNNING_CURRENT_THRESHOLD_A 0.35

// Isolated AC analog sensor calibration (low-voltage conditioned 0-3.3V ADC inputs)
#define ENABLE_ZMPT101B true
#define ZMPT101B_CALIBRATION_VRMS_PER_ADC_VRMS 260.0
#define ZMPT101B_NOISE_FLOOR_V 5.0

#define ENABLE_ACS712 true
// Example: ACS712-20A has 0.100 V/A at 5V output; with 10k/20k divider (ratio 0.667),
// ADC sees 0.0667 V/A -> sensitivity at ADC = 0.0667 V/A -> A/V_adc_rms = 15.0.
#define ACS712_AMPS_PER_ADC_VRMS 15.0
#define ACS712_NOISE_FLOOR_A 0.08

#define ADC_SAMPLE_COUNT 200U
#define ADC_SAMPLE_INTERVAL_US 500UL
#define ADC_REF_VOLTAGE 3.3
#define ADC_MAX_COUNTS 4095.0

// Task watchdog timeout (seconds)
#define WATCHDOG_TIMEOUT_S 15U
