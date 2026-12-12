/**
 * TypeScript definitions matching contracts/telemetry.schema.json (v1.0).
 *
 * Advisory-only telemetry contract for MotorGuard AI.
 * No command or control payload types exist in v1.
 */

export type SchemaVersion = "1.0";

export type MotorState =
  | "running"
  | "stopped"
  | "starting"
  | "tripped"
  | "unknown";

export type AlarmState = "normal" | "warning" | "critical";

export type MeasurementStatus = "ok" | "fault" | "missing";

export type MeasurementUnit = "C" | "rpm" | "Hz" | "V" | "A" | "g" | "";

export type MeasurementKey =
  | "temperature_c"
  | "rpm"
  | "frequency_hz"
  | "voltage_v"
  | "current_a"
  | "voltage_v_l1"
  | "voltage_v_l2"
  | "voltage_v_l3"
  | "current_a_l1"
  | "current_a_l2"
  | "current_a_l3"
  | "vibration_rms_g"
  | "vibration_peak_g"
  | "vibration_crest_factor"
  | "vibration_kurtosis";

export interface MeasurementUnitMap {
  temperature_c: "C";
  rpm: "rpm";
  frequency_hz: "Hz";
  voltage_v: "V";
  current_a: "A";
  voltage_v_l1: "V";
  voltage_v_l2: "V";
  voltage_v_l3: "V";
  current_a_l1: "A";
  current_a_l2: "A";
  current_a_l3: "A";
  vibration_rms_g: "g";
  vibration_peak_g: "g";
  vibration_crest_factor: "";
  vibration_kurtosis: "";
}

export const MEASUREMENT_UNITS: Readonly<MeasurementUnitMap> = {
  temperature_c: "C",
  rpm: "rpm",
  frequency_hz: "Hz",
  voltage_v: "V",
  current_a: "A",
  voltage_v_l1: "V",
  voltage_v_l2: "V",
  voltage_v_l3: "V",
  current_a_l1: "A",
  current_a_l2: "A",
  current_a_l3: "A",
  vibration_rms_g: "g",
  vibration_peak_g: "g",
  vibration_crest_factor: "",
  vibration_kurtosis: "",
} as const;

export interface OkMeasurementReading<U extends MeasurementUnit = MeasurementUnit> {
  value: number;
  unit: U;
  status: "ok";
}

export interface NonOkMeasurementReading<U extends MeasurementUnit = MeasurementUnit> {
  value: null;
  unit: U;
  status: "fault" | "missing";
}

export type MeasurementReading<U extends MeasurementUnit = MeasurementUnit> =
  | OkMeasurementReading<U>
  | NonOkMeasurementReading<U>;

export type TelemetryMeasurements = {
  [K in MeasurementKey]?: MeasurementReading<MeasurementUnitMap[K]>;
};

export interface TelemetryPayload {
  schema_version: SchemaVersion;
  device_id: string;
  motor_profile_id: string;
  timestamp: string;
  state: MotorState;
  firmware_version: string;
  alarm_state: AlarmState;
  measurements: TelemetryMeasurements;
}

export type DeviceOnlineStatus = "online" | "offline";
