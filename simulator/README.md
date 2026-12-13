# MotorGuard AI — Motor Simulator (`simulator`)

Deterministic telemetry and fault simulator (**SIMULATED DATA ONLY**). Publishes contract-validated JSON payloads matching [`contracts/telemetry.schema.json`](../contracts/telemetry.schema.json) and writes a ground-truth CSV (`timestamp,device_id,scenario,label,simulated`) alongside structured logs (`"simulated": true`).

> **Strict Separation**: Labels and `"simulated": true` appear **only** in the ground-truth CSV and simulator logs — never in MQTT telemetry payloads (forbidden by the schema's `additionalProperties: false` rule).

## Supported Scenarios

- `normal`: Rated motor profile values with Gaussian noise and smooth load variation.
- `overheating`: Monotonic upward temperature ramp crossing warning and critical thresholds.
- `bearing_wear`: Synthetic acceleration signal (shaft-frequency sine + noise + periodic decaying impulses) processed through [`ml/features.py`](../ml/features.py) causing rising RMS, peak, crest factor, and kurtosis.
- `overload`: Current ramps above rated limits with increased slip and temperature rise.
- `sensor_disconnect`: `temperature_c` transitions to `status: "fault"` with `value: null`.
- `rpm_stuck`: `rpm` remains frozen while load and current vary.
- `voltage_sag`: Supply voltage dips below critical threshold during the sag window.
- `phase_loss`: **Three-phase profiles only** (e.g. `MG-MOTOR-002`); one phase (`l3`) voltage and current drop near zero while healthy phases carry elevated current.
- `comms_loss`: Suppresses telemetry publishing during the outage window and resumes afterward.

## CLI Usage

Single-device dry run (deterministic output, no MQTT broker required):

```powershell
python -m simulator --device MG-DEV-001 --profile MG-MOTOR-001 --scenario bearing_wear --rate-hz 1 --seed 42 --duration-s 600 --dry-run
```

Live publish to Docker Compose Mosquitto (uses `MQTT_DEVICE_USER` and `MQTT_DEVICE_PASSWORD` from `.env` or `--username` / `--password`):

```powershell
python -m simulator --device MG-DEV-001 --profile MG-MOTOR-001 --scenario normal --rate-hz 1 --seed 42 --duration-s 600 --broker localhost
```

Multi-device simulation via `--devices-file`:

```powershell
python -m simulator --devices-file simulator/examples/devices.json --rate-hz 1 --seed 42 --duration-s 600 --broker localhost
```

Subscribing via Compose Mosquitto (`mosquitto_sub` using backend credentials):

```powershell
docker compose exec mosquitto mosquitto_sub -h localhost -p 1883 -u "$env:MQTT_BACKEND_USER" -P "$env:MQTT_BACKEND_PASSWORD" -t "motorguard/v1/#" -v
```
