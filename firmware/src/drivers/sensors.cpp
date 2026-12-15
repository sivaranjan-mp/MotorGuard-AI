#include "sensors.h"

#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <Arduino.h>
#include <DHT.h>
#include <Wire.h>
#include <cmath>
#include <vector>

#include "app_config.h"

namespace motorguard::drivers {

namespace {

DHT* g_dht = nullptr;
Adafruit_MPU6050 g_mpu;

portMUX_TYPE g_rpm_mux = portMUX_INITIALIZER_UNLOCKED;
RpmPulseFilter* g_rpm_filter = nullptr;
uint32_t g_last_pulse_ms = 0;
bool g_ever_saw_pulse = false;

void IRAM_ATTR on_hall_pulse_isr() {
    const uint64_t now_us = static_cast<uint64_t>(micros());
    const uint32_t now_ms = millis();
    portENTER_CRITICAL_ISR(&g_rpm_mux);
    if (g_rpm_filter != nullptr && g_rpm_filter->record_pulse(now_us)) {
        g_last_pulse_ms = now_ms;
        g_ever_saw_pulse = true;
    }
    portEXIT_CRITICAL_ISR(&g_rpm_mux);
}

}  // namespace

Dht11TemperatureDriver::Dht11TemperatureDriver(int data_pin, uint32_t min_read_interval_ms)
    : data_pin_(data_pin), min_read_interval_ms_(min_read_interval_ms) {}

void Dht11TemperatureDriver::begin() {
    if (g_dht == nullptr) {
        g_dht = new DHT(data_pin_, DHT11);
    }
    g_dht->begin();
    initialized_ = true;
}

MeasurementReading Dht11TemperatureDriver::read(uint32_t now_ms) {
    if (!initialized_ || g_dht == nullptr) {
        return MeasurementReading::fault("C");
    }
    if (last_read_ms_ != 0U && (now_ms - last_read_ms_) < min_read_interval_ms_) {
        return cached_;
    }

    last_read_ms_ = now_ms;
    const float temp_c = g_dht->readTemperature();
    if (std::isnan(temp_c) || !std::isfinite(temp_c)) {
        cached_ = MeasurementReading::fault("C");
        return cached_;
    }
    cached_ = MeasurementReading::ok(static_cast<double>(temp_c), "C");
    return cached_;
}

Mpu6050VibrationDriver::Mpu6050VibrationDriver(
    int sda_pin,
    int scl_pin,
    uint32_t sample_rate_hz)
    : sda_pin_(sda_pin), scl_pin_(scl_pin), sample_rate_hz_(sample_rate_hz) {}

bool Mpu6050VibrationDriver::begin() {
    Wire.begin(sda_pin_, scl_pin_);
    if (!g_mpu.begin(MPU6050_I2CADDR_DEFAULT, &Wire)) {
        healthy_ = false;
        return false;
    }
    g_mpu.setAccelerometerRange(MPU6050_RANGE_8_G);
    g_mpu.setGyroRange(MPU6050_RANGE_250_DEG);
    g_mpu.setFilterBandwidth(MPU6050_BAND_94_HZ);
    healthy_ = true;
    return true;
}

VibrationFeatures Mpu6050VibrationDriver::sample_window() {
    VibrationFeatures invalid_out;
    if (!healthy_) {
        if (!begin()) {
            return invalid_out;
        }
    }

    constexpr std::size_t kSamples = VIBRATION_WINDOW_SAMPLES;
    std::vector<double> ax(kSamples);
    std::vector<double> ay(kSamples);
    std::vector<double> az(kSamples);
    std::vector<double> dyn(kSamples);

    const uint32_t period_us = (sample_rate_hz_ > 0U) ? (1000000UL / sample_rate_hz_) : 5000UL;
    constexpr double kMetersPerSec2ToG = 1.0 / 9.80665;

    for (std::size_t i = 0; i < kSamples; ++i) {
        const uint32_t t_start = micros();
        sensors_event_t accel;
        sensors_event_t gyro;
        sensors_event_t temp;
        if (!g_mpu.getEvent(&accel, &gyro, &temp)) {
            healthy_ = false;
            return invalid_out;
        }
        ax[i] = static_cast<double>(accel.acceleration.x) * kMetersPerSec2ToG;
        ay[i] = static_cast<double>(accel.acceleration.y) * kMetersPerSec2ToG;
        az[i] = static_cast<double>(accel.acceleration.z) * kMetersPerSec2ToG;

        const uint32_t elapsed = micros() - t_start;
        if (elapsed < period_us) {
            delayMicroseconds(period_us - elapsed);
        }
    }

    if (!extract_dominant_dynamic_axis(ax.data(), ay.data(), az.data(), dyn.data(), kSamples)) {
        healthy_ = false;
        return invalid_out;
    }
    return compute_vibration_features(dyn.data(), kSamples);
}

HallRpmDriver::HallRpmDriver(
    int gpio_pin,
    uint32_t pulses_per_rev,
    uint32_t debounce_us,
    uint32_t timeout_ms)
    : gpio_pin_(gpio_pin), pulses_per_rev_(pulses_per_rev), timeout_ms_(timeout_ms) {
    if (g_rpm_filter == nullptr) {
        g_rpm_filter = new RpmPulseFilter(debounce_us);
    }
}

void HallRpmDriver::begin() {
    pinMode(gpio_pin_, INPUT_PULLUP);
    last_window_ms_ = millis();
    attachInterrupt(digitalPinToInterrupt(gpio_pin_), on_hall_pulse_isr, FALLING);
}

MeasurementReading HallRpmDriver::read_window(uint32_t now_ms, MotorState motor_state) {
    uint32_t pulses = 0;
    uint32_t last_pulse_ms = 0;
    bool ever_saw = false;

    portENTER_CRITICAL(&g_rpm_mux);
    if (g_rpm_filter != nullptr) {
        pulses = g_rpm_filter->accepted_pulses();
        g_rpm_filter->reset_window_count();
    }
    last_pulse_ms = g_last_pulse_ms;
    ever_saw = g_ever_saw_pulse;
    portEXIT_CRITICAL(&g_rpm_mux);

    const uint32_t elapsed_ms = now_ms - last_window_ms_;
    last_window_ms_ = now_ms;

    const uint32_t ms_since_last = ever_saw ? (now_ms - last_pulse_ms) : timeout_ms_;
    return compute_rpm_reading(
        pulses,
        elapsed_ms,
        pulses_per_rev_,
        ms_since_last,
        timeout_ms_,
        motor_state,
        ever_saw);
}

AdcAcSensorDriver::AdcAcSensorDriver(
    int adc_pin,
    bool enabled,
    const AcSensorConfig& cfg,
    const char* unit)
    : adc_pin_(adc_pin), enabled_(enabled), cfg_(cfg), unit_(unit) {}

void AdcAcSensorDriver::begin() {
    pinMode(adc_pin_, INPUT);
    analogReadResolution(12);
}

MeasurementReading AdcAcSensorDriver::read_rms() {
    if (!enabled_) {
        return MeasurementReading::missing(unit_);
    }

    constexpr std::size_t kAdcSamples = ADC_SAMPLE_COUNT;
    std::vector<double> volts(kAdcSamples);
    for (std::size_t i = 0; i < kAdcSamples; ++i) {
        const uint32_t mv = analogReadMilliVolts(adc_pin_);
        volts[i] = static_cast<double>(mv) / 1000.0;
        delayMicroseconds(ADC_SAMPLE_INTERVAL_US);
    }
    return compute_ac_rms_measurement(volts.data(), kAdcSamples, cfg_, unit_);
}

}  // namespace motorguard::drivers
