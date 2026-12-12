# MotorGuard AI — Telemetry Data Contract (v1.0)

> **Advisory-Only Notice**: MotorGuard AI is an academic monitoring prototype. Software telemetry and alarms are strictly advisory. No MQTT topic, schema field, or API payload may actuate a contactor, relay, or motor power supply, and no automatic restart logic exists anywhere in the system. All example JSON files under `contracts/examples/` contain **simulated** values for schema testing only.

## 1. MQTT Topics (v1)

| Topic | Direction | QoS | Retained | Payload |
| --- | --- | --- | --- | --- |
| `motorguard/v1/{device_id}/telemetry` | Device / Simulator -> Broker -> Backend | 1 | `false` | JSON matching `contracts/telemetry.schema.json` |
| `motorguard/v1/{device_id}/status` | Device / Simulator -> Broker -> Backend | 1 | `true` | Plain text `"online"` or `"offline"` |

### Last Will and Testament (LWT) & Availability

- On MQTT connect, a device configures an LWT on `motorguard/v1/{device_id}/status` with payload `"offline"`, `retain=true`, and QoS `1`.
- Immediately after connecting, the device publishes `"online"` to `motorguard/v1/{device_id}/status` with `retain=true`.
- On graceful disconnect, the device publishes `"offline"` (`retain=true`) before closing.

### No Command or Control Topics in v1

**No command or control topics exist in v1.** MotorGuard AI devices do not subscribe to actuation, relay, contactor, or restart topics. Real electrical protection is handled solely by independent, rated hardware.

---

## 2. Telemetry JSON Payload (`contracts/telemetry.schema.json`)

Schema version: **JSON Schema Draft 2020-12**, with `additionalProperties: false` at the root, inside `measurements`, and inside every measurement object.

### Top-Level Fields

| Field | Type | Constraints |
| --- | --- | --- |
| `schema_version` | `string` | Constant `"1.0"` |
| `device_id` | `string` | Pattern `^MG-DEV-[0-9]{3}$` |
| `motor_profile_id` | `string` | Pattern `^MG-MOTOR-[0-9]{3}$` |
| `timestamp` | `string` | ISO 8601 UTC date-time ending in `Z` (e.g. `2026-12-12T09:00:00Z`) |
| `state` | `string` | Enum: `running`, `stopped`, `starting`, `tripped`, `unknown` |
| `firmware_version` | `string` | Semantic Versioning 2.0.0 string (e.g. `1.0.0`, `1.2.0-rc.1+build.42`) |
| `alarm_state` | `string` | Enum: `normal`, `warning`, `critical` |
| `measurements` | `object` | Non-empty map (`minProperties: 1`) of allowed channel keys |

### Measurement Entry Shape

Each key in `measurements` maps to:

```json
{
  "value": 48.5,
  "unit": "C",
  "status": "ok"
}
```

- `status`: `"ok" | "fault" | "missing"`
  - When `status` is `"ok"`, `value` **must** be a finite JSON number (booleans and `null` are invalid).
  - When `status` is `"fault"` or `"missing"`, `value` **must** be `null`.
- Note: Sensor faults (`status: "fault"` or `"missing"`) are represented separately from motor fault/alarm conditions.

### Allowed Measurement Keys and Fixed Units

A measurement whose `unit` does not match its key is invalid.

| Key | Fixed `unit` | Description |
| --- | --- | --- |
| `temperature_c` | `"C"` | Motor / bearing temperature (°C) |
| `rpm` | `"rpm"` | Shaft rotational speed |
| `frequency_hz` | `"Hz"` | Supply electrical frequency |
| `voltage_v` | `"V"` | Single-phase RMS voltage |
| `current_a` | `"A"` | Single-phase RMS current |
| `voltage_v_l1` | `"V"` | Three-phase L1 voltage |
| `voltage_v_l2` | `"V"` | Three-phase L2 voltage |
| `voltage_v_l3` | `"V"` | Three-phase L3 voltage |
| `current_a_l1` | `"A"` | Three-phase L1 current |
| `current_a_l2` | `"A"` | Three-phase L2 current |
| `current_a_l3` | `"A"` | Three-phase L3 current |
| `vibration_rms_g` | `"g"` | RMS vibration acceleration |
| `vibration_peak_g` | `"g"` | Peak vibration acceleration |
| `vibration_crest_factor` | `""` | Dimensionless crest factor |
| `vibration_kurtosis` | `""` | Dimensionless kurtosis |

---

## 3. Contract Implementations & Examples

- **JSON Schema**: [`contracts/telemetry.schema.json`](../contracts/telemetry.schema.json)
- **Pydantic v2 Models**: [`backend/app/schemas/telemetry.py`](../backend/app/schemas/telemetry.py)
- **TypeScript Types**: [`dashboard/src/types/telemetry.ts`](../dashboard/src/types/telemetry.ts)
- **Simulated Examples**: `contracts/examples/valid_*.json` and `contracts/examples/invalid_*.json`
- **Parity Tests**: [`backend/tests/test_contract.py`](../backend/tests/test_contract.py)
