# MotorGuard AI — ESP32 Firmware (`/firmware`)

Advisory-only telemetry node firmware for an **ESP32 DevKit** built with PlatformIO and the Arduino framework.

> **SAFETY & ISOLATION NOTICE (READ BEFORE WIRING)**
> - **NEVER connect mains voltage (110V/230V/400V AC) directly to the ESP32 or breadboard.**
> - **All measurement inputs to the ESP32 MUST be low-voltage (`0–3.3V` max) and galvanically isolated** from mains circuits (via the ZMPT101B isolation transformer module and ACS712 Hall-effect isolated current sensor module, with resistor level shifting on any 5V-powered sensor outputs).
> - **Advisory Only / Zero Control:** No GPIO output drives any relay, contactor, SSR, or motor power circuit. The firmware never subscribes to MQTT command topics. Real motor protection must be performed by independent, rated hardware.

---

## Confirmed Hardware & Exact Pinout

| Subsystem | Module / Sensor | ESP32 Pin | Signal Level & Wiring Notes |
| --- | --- | --- | --- |
| **Temperature** | **DHT11** | `GPIO 4` | Power `VCC` -> `3.3V`, `GND` -> `GND`, `DATA` -> `GPIO 4` with `10 kΩ` pull-up resistor to `3.3V` (built-in on most 3-pin PCB modules). |
| **Vibration** | **MPU6050** (I2C) | `SDA = GPIO 21`, `SCL = GPIO 22` | Power `VCC` -> `3.3V`, `GND` -> `GND`, `AD0` -> `GND` (I2C address `0x68`). Keep I2C leads short and mount sensor rigidly to motor housing. |
| **Speed (RPM)** | **A3144 Hall Effect Magnetic Sensor** | `GPIO 27` | Power `VCC` -> `3.3V` (or `5V` if module open-collector output pulled up to `3.3V` ONLY), `GND` -> `GND`, `DO` -> `GPIO 27` (`INPUT_PULLUP`, falling-edge interrupt). Attach magnet to non-conductive shaft hub/fan shroud. |
| **AC Voltage** | **ZMPT101B** Isolated AC Voltage Module | `GPIO 34` (`ADC1_CH6`) | Power `VCC` -> `3.3V` (or `5V` with output clamped/divided so `OUT` never exceeds `3.3V` DC peak!). Mains-side terminal block must be enclosed and rated; low-voltage output `OUT` -> `GPIO 34`, `GND` -> `GND`. |
| **AC Current** | **ACS712** Isolated Hall Current Sensor | `GPIO 35` (`ADC1_CH7`) | ACS712 typically requires `VCC = 5V` (`VIN` USB 5V), which centers `VIOUT` at `2.5V` with swings up to `~4.5V`. **Use a `10 kΩ` / `20 kΩ` resistor voltage divider** (`VIOUT -> 10k -> GPIO 35 -> 20k -> GND`) to scale `0–5V` down to `0–3.33V` max before `GPIO 35`. |

---

## Architecture

- **`lib/motorguard_core/` (Pure C++17, zero Arduino dependencies):**
  - `rpm_calc`: pulse-count RPM math, microsecond debounce (`RpmPulseFilter`), and running-state pulse-loss timeout (`status=fault, value=null`).
  - `vibration_features`: RMS, peak, crest factor, and Pearson kurtosis matching `ml/features.py`, plus 3-axis gravity/DC removal.
  - `electrical_calc`: AC RMS extraction over ADC sample windows with DC-bias rail fault detection (`status=fault, value=null` if open/shorted).
  - `plausibility`: physical range checks and active-motor stuck-value detection.
  - `telemetry_json`: builds JSON strictly matching `contracts/telemetry.schema.json` using `ArduinoJson`.
  - `backoff`: exponential reconnect delay calculation.
- **`src/drivers/` & `src/main.cpp` (ESP32 Hardware & Networking):**
  - Hardware drivers for DHT11, MPU6050, A3144 ISR, ZMPT101B, and ACS712.
  - Wi-Fi & MQTT (`PubSubClient`) with exponential-backoff reconnect, retained Last Will `"offline"` and connect `"online"` on `motorguard/v1/<DEVICE_ID>/status`, NTP UTC timestamps, and ESP32 Task Watchdog (`esp_task_wdt`).

---

## Configuration & Credentials

1. Copy the template config file:
   ```powershell
   Copy-Item firmware\include\config.example.h firmware\include\config.h
   ```
2. Edit `firmware/include/config.h` with your Wi-Fi SSID/password, MQTT broker host, `MQTT_USERNAME`, `MQTT_PASSWORD`, `DEVICE_ID`, `MOTOR_PROFILE_ID`, and calibrated `ZMPT101B_CALIBRATION_VRMS_PER_ADC_VRMS` / `ACS712_AMPS_PER_ADC_VRMS` values.
3. `firmware/include/config.h` is gitignored — **never commit real credentials**.

---

## Build & Native Tests (PlatformIO)

```powershell
# Run pure-logic native PC unit tests
pio test -e native

# Compile ESP32 firmware
pio run -e esp32dev

# Upload & monitor (when ESP32 DevKit is connected over USB)
pio run -e esp32dev -t upload
pio device monitor -b 115200
```
