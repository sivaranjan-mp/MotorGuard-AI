import type {
  MeasurementKey,
  MeasurementReading,
  MeasurementStatus,
  TelemetryMeasurements,
} from "../types/telemetry";

export const MEASUREMENT_LABELS: Readonly<Record<MeasurementKey, string>> = {
  temperature_c: "Temperature",
  rpm: "Speed",
  frequency_hz: "Frequency",
  voltage_v: "Voltage",
  current_a: "Current",
  voltage_v_l1: "Voltage L1",
  voltage_v_l2: "Voltage L2",
  voltage_v_l3: "Voltage L3",
  current_a_l1: "Current L1",
  current_a_l2: "Current L2",
  current_a_l3: "Current L3",
  vibration_rms_g: "Vibration RMS",
  vibration_peak_g: "Vibration Peak",
  vibration_crest_factor: "Crest Factor",
  vibration_kurtosis: "Kurtosis",
};

const PRECISION_BY_KEY: Partial<Record<MeasurementKey, number>> = {
  temperature_c: 1,
  rpm: 0,
  frequency_hz: 2,
  voltage_v: 1,
  voltage_v_l1: 1,
  voltage_v_l2: 1,
  voltage_v_l3: 1,
  current_a: 2,
  current_a_l1: 2,
  current_a_l2: 2,
  current_a_l3: 2,
  vibration_rms_g: 3,
  vibration_peak_g: 3,
  vibration_crest_factor: 2,
  vibration_kurtosis: 2,
};

export function formatMeasurementValue(
  reading: MeasurementReading | undefined | null,
  key?: MeasurementKey,
): string {
  if (!reading || reading.value === null || !Number.isFinite(reading.value)) {
    return "no data";
  }
  const decimals = key !== undefined ? (PRECISION_BY_KEY[key] ?? 2) : 2;
  return reading.value.toFixed(decimals);
}

export function formatReadingWithUnit(
  reading: MeasurementReading | undefined | null,
  key?: MeasurementKey,
): { valueText: string; unitText: string; isNull: boolean } {
  if (!reading || reading.value === null || !Number.isFinite(reading.value)) {
    return {
      valueText: "no data",
      unitText: reading?.unit ?? "",
      isNull: true,
    };
  }
  return {
    valueText: formatMeasurementValue(reading, key),
    unitText: reading.unit,
    isNull: false,
  };
}

export function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) {
    return "Never seen";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function formatShortTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export interface ChannelSensorStatus {
  key: MeasurementKey;
  label: string;
  status: MeasurementStatus;
  unit: string;
  valueText: string;
}

export function extractSensorStatuses(
  measurements: TelemetryMeasurements | null | undefined,
): ChannelSensorStatus[] {
  if (!measurements) {
    return [];
  }
  const result: ChannelSensorStatus[] = [];
  for (const key of Object.keys(measurements) as MeasurementKey[]) {
    const reading = measurements[key];
    if (!reading) {
      continue;
    }
    result.push({
      key,
      label: MEASUREMENT_LABELS[key],
      status: reading.status,
      unit: reading.unit,
      valueText: formatMeasurementValue(reading, key),
    });
  }
  return result;
}
