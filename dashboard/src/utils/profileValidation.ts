import type { MotorType, ThresholdEntrySchema } from "../types/api";
import {
  MEASUREMENT_UNITS,
  type MeasurementKey,
  type MeasurementUnit,
} from "../types/telemetry";

export interface ThresholdDraft {
  unit: MeasurementUnit;
  warn_min: string;
  warn_max: string;
  critical_min: string;
  critical_max: string;
  clear_min: string;
  clear_max: string;
  hysteresis: string;
  label: string;
}

export interface ProfileFormDraft {
  motor_type: MotorType;
  rated_voltage_v: string;
  rated_current_a: string;
  rated_frequency_hz: string;
  rated_speed_rpm: string;
  pole_count: string;
  duty_class: string;
  thresholds_label: string;
  thresholds: Partial<Record<MeasurementKey, ThresholdDraft>>;
}

export interface ProfileValidationResult {
  valid: boolean;
  formErrors: string[];
  channelErrors: Partial<Record<MeasurementKey, string[]>>;
  parsedNameplate?: {
    motor_type: MotorType;
    rated_voltage_v: number;
    rated_current_a: number;
    rated_frequency_hz: number;
    rated_speed_rpm: number;
    pole_count: number;
    duty_class: string;
    thresholds_label: string | null;
  };
  parsedThresholds?: Partial<Record<MeasurementKey, ThresholdEntrySchema>>;
}

function parseOptionalFinite(
  raw: string,
  fieldName: string,
  errors: string[],
): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") {
    return null;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    errors.push(`${fieldName} must be a finite number`);
    return null;
  }
  return num;
}

function parsePositiveFinite(
  raw: string,
  fieldName: string,
  errors: string[],
): number {
  const trimmed = raw.trim();
  if (trimmed === "") {
    errors.push(`${fieldName} is required`);
    return 0;
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num <= 0) {
    errors.push(`${fieldName} must be > 0`);
    return 0;
  }
  return num;
}

export function validateThresholdEntry(
  channelKey: MeasurementKey,
  draft: ThresholdDraft,
): { errors: string[]; parsed?: ThresholdEntrySchema } {
  const errors: string[] = [];

  const expectedUnit = MEASUREMENT_UNITS[channelKey];
  if (draft.unit !== expectedUnit) {
    errors.push(
      `Threshold '${channelKey}' requires unit '${expectedUnit}', got '${draft.unit}'`,
    );
  }

  const warnMin = parseOptionalFinite(draft.warn_min, "warn_min", errors);
  const warnMax = parseOptionalFinite(draft.warn_max, "warn_max", errors);
  const criticalMin = parseOptionalFinite(
    draft.critical_min,
    "critical_min",
    errors,
  );
  const criticalMax = parseOptionalFinite(
    draft.critical_max,
    "critical_max",
    errors,
  );
  const clearMin = parseOptionalFinite(draft.clear_min, "clear_min", errors);
  const clearMax = parseOptionalFinite(draft.clear_max, "clear_max", errors);
  const hysteresis = parseOptionalFinite(
    draft.hysteresis,
    "hysteresis",
    errors,
  );

  if (draft.label.length > 128) {
    errors.push("label must be at most 128 characters");
  }

  // Match backend ThresholdEntrySchema._validate_warn_inside_critical rules
  if (criticalMin !== null && warnMin !== null && !(criticalMin < warnMin)) {
    errors.push("warn_min must be strictly greater than critical_min");
  }
  if (warnMax !== null && criticalMax !== null && !(warnMax < criticalMax)) {
    errors.push("warn_max must be strictly less than critical_max");
  }
  if (warnMin !== null && warnMax !== null && !(warnMin < warnMax)) {
    errors.push("warn_min must be strictly less than warn_max");
  }
  if (
    criticalMin !== null &&
    criticalMax !== null &&
    !(criticalMin < criticalMax)
  ) {
    errors.push("critical_min must be strictly less than critical_max");
  }
  if (criticalMin !== null && warnMax !== null && !(criticalMin < warnMax)) {
    errors.push("warn_max must be strictly greater than critical_min");
  }
  if (warnMin !== null && criticalMax !== null && !(warnMin < criticalMax)) {
    errors.push("warn_min must be strictly less than critical_max");
  }
  if (clearMin !== null && clearMax !== null && !(clearMin < clearMax)) {
    errors.push("clear_min must be strictly less than clear_max");
  }
  if (hysteresis !== null && hysteresis < 0) {
    errors.push("hysteresis must be >= 0");
  }

  if (errors.length > 0) {
    return { errors };
  }

  return {
    errors: [],
    parsed: {
      unit: expectedUnit,
      warn_min: warnMin,
      warn_max: warnMax,
      critical_min: criticalMin,
      critical_max: criticalMax,
      clear_min: clearMin,
      clear_max: clearMax,
      hysteresis,
      label: draft.label.trim().length > 0 ? draft.label.trim() : null,
    },
  };
}

export function validateProfileDraft(
  draft: ProfileFormDraft,
): ProfileValidationResult {
  const formErrors: string[] = [];
  const channelErrors: Partial<Record<MeasurementKey, string[]>> = {};

  const ratedVoltage = parsePositiveFinite(
    draft.rated_voltage_v,
    "rated_voltage_v",
    formErrors,
  );
  const ratedCurrent = parsePositiveFinite(
    draft.rated_current_a,
    "rated_current_a",
    formErrors,
  );
  const ratedFrequency = parsePositiveFinite(
    draft.rated_frequency_hz,
    "rated_frequency_hz",
    formErrors,
  );
  const ratedSpeed = parsePositiveFinite(
    draft.rated_speed_rpm,
    "rated_speed_rpm",
    formErrors,
  );

  const poleRaw = draft.pole_count.trim();
  const poleCount = Number(poleRaw);
  if (
    poleRaw === "" ||
    !Number.isInteger(poleCount) ||
    poleCount < 2 ||
    poleCount > 24
  ) {
    formErrors.push("pole_count must be an integer between 2 and 24");
  }

  const dutyClass = draft.duty_class.trim();
  if (dutyClass.length < 1 || dutyClass.length > 32) {
    formErrors.push("duty_class must be between 1 and 32 characters");
  }

  if (draft.thresholds_label.length > 128) {
    formErrors.push("thresholds_label must be at most 128 characters");
  }

  const keys = Object.keys(draft.thresholds) as MeasurementKey[];
  if (keys.length === 0) {
    formErrors.push("thresholds must contain at least one channel");
  }

  const parsedThresholds: Partial<Record<MeasurementKey, ThresholdEntrySchema>> =
    {};

  for (const key of keys) {
    const entry = draft.thresholds[key];
    if (!entry) {
      continue;
    }
    const res = validateThresholdEntry(key, entry);
    if (res.errors.length > 0) {
      channelErrors[key] = res.errors;
    } else if (res.parsed) {
      parsedThresholds[key] = res.parsed;
    }
  }

  const hasChannelErrors = Object.keys(channelErrors).length > 0;
  if (formErrors.length > 0 || hasChannelErrors) {
    return {
      valid: false,
      formErrors,
      channelErrors,
    };
  }

  return {
    valid: true,
    formErrors: [],
    channelErrors: {},
    parsedNameplate: {
      motor_type: draft.motor_type,
      rated_voltage_v: ratedVoltage,
      rated_current_a: ratedCurrent,
      rated_frequency_hz: ratedFrequency,
      rated_speed_rpm: ratedSpeed,
      pole_count: poleCount,
      duty_class: dutyClass,
      thresholds_label:
        draft.thresholds_label.trim().length > 0
          ? draft.thresholds_label.trim()
          : null,
    },
    parsedThresholds,
  };
}
