#pragma once

#include <cstdint>

#include "electrical_calc.h"
#include "rpm_calc.h"
#include "telemetry_types.h"
#include "vibration_features.h"

namespace motorguard::drivers {

class Dht11TemperatureDriver {
public:
    Dht11TemperatureDriver(int data_pin, uint32_t min_read_interval_ms);
    void begin();
    MeasurementReading read(uint32_t now_ms);

private:
    int data_pin_;
    uint32_t min_read_interval_ms_;
    uint32_t last_read_ms_ = 0;
    bool initialized_ = false;
    MeasurementReading cached_ = MeasurementReading::missing("C");
};

class Mpu6050VibrationDriver {
public:
    Mpu6050VibrationDriver(int sda_pin, int scl_pin, uint32_t sample_rate_hz);
    bool begin();
    VibrationFeatures sample_window();
    bool is_healthy() const { return healthy_; }

private:
    int sda_pin_;
    int scl_pin_;
    uint32_t sample_rate_hz_;
    bool healthy_ = false;
};

class HallRpmDriver {
public:
    HallRpmDriver(int gpio_pin, uint32_t pulses_per_rev, uint32_t debounce_us, uint32_t timeout_ms);
    void begin();
    MeasurementReading read_window(uint32_t now_ms, MotorState motor_state);

private:
    int gpio_pin_;
    uint32_t pulses_per_rev_;
    uint32_t timeout_ms_;
    uint32_t last_window_ms_ = 0;
};

class AdcAcSensorDriver {
public:
    AdcAcSensorDriver(
        int adc_pin,
        bool enabled,
        const AcSensorConfig& cfg,
        const char* unit);
    void begin();
    MeasurementReading read_rms();

private:
    int adc_pin_;
    bool enabled_;
    AcSensorConfig cfg_;
    const char* unit_;
};

}  // namespace motorguard::drivers
