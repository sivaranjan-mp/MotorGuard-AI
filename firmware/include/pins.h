#pragma once

// MotorGuard AI ESP32 DevKit GPIO Pin Assignments (ADAPTED TO USER HARDWARE)
// SAFETY: All pins below are sensing inputs or sensor buses ONLY.
// NO GPIO output in this firmware drives any relay, contactor, SSR, or motor supply.

// DHT11 Temperature Sensor (3.3V, 10k pull-up resistor to 3.3V)
constexpr int PIN_DHT11_DATA = 4;

// MPU6050 Accelerometer over Hardware I2C (3.3V)
constexpr int PIN_I2C_SDA = 21;
constexpr int PIN_I2C_SCL = 22;

// A3144 Hall Effect Magnetic RPM Sensor (open-collector output with pull-up to 3.3V)
constexpr int PIN_RPM_HALL_SENSOR = 27;

// ZMPT101B Isolated AC Voltage Sensor Module (ADC1_CH6, input-only, conditioned 0-3.3V)
constexpr int PIN_ZMPT101B_ADC = 34;

// ACS712 Isolated Hall Current Sensor Module (ADC1_CH7, input-only, via 5V->3.3V divider)
constexpr int PIN_ACS712_ADC = 35;
