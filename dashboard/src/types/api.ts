import type {
  AlarmState,
  DeviceOnlineStatus,
  MeasurementKey,
  MeasurementUnit,
  MotorState,
  TelemetryMeasurements,
} from "./telemetry";

export type UserRole = "admin" | "engineer" | "operator";

export type DeviceStatus = DeviceOnlineStatus | "unknown";

export type EventCategory = "motor_fault" | "sensor_fault" | "system";

export type EventSeverity = "info" | "warning" | "critical";

export type DownsampleInterval = "10s" | "30s" | "1m" | "5m" | "15m" | "1h";

export type SortOrder = "asc" | "desc";

export interface LoginRequest {
  username: string;
  password: string;
}

export interface RefreshRequest {
  refresh_token: string;
}

export interface LogoutRequest {
  refresh_token?: string | null;
}

export interface UserSummary {
  id: number;
  username: string;
  role: UserRole;
  is_active: boolean;
  all_devices_access: boolean;
  permitted_device_ids: string[];
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: "bearer";
  expires_in: number;
  user: UserSummary;
}

export type MotorType = "single_phase" | "three_phase";

export type SseEventTransition = "open" | "update" | "clear";

export interface TelemetryPointResponse {
  id?: number | null;
  device_id: string;
  ts: string;
  state: MotorState;
  alarm_state: AlarmState;
  measurements: TelemetryMeasurements;
  received_at?: string | null;
  sample_count: number;
}

export interface ThresholdEntrySchema {
  unit: MeasurementUnit;
  warn_min?: number | null;
  warn_max?: number | null;
  critical_min?: number | null;
  critical_max?: number | null;
  clear_min?: number | null;
  clear_max?: number | null;
  hysteresis?: number | null;
  label?: string | null;
}

export type MotorThresholds = {
  label?: string;
} & Partial<Record<MeasurementKey, ThresholdEntrySchema>>;

export interface MotorProfileResponse {
  id: string;
  motor_type: MotorType;
  rated_voltage_v: number;
  rated_current_a: number;
  rated_frequency_hz: number;
  rated_speed_rpm: number;
  pole_count: number;
  duty_class: string;
  thresholds: Record<string, unknown>;
  created_at: string;
}

export interface MotorListItemResponse {
  device_id: string;
  motor_profile_id: string;
  name: string;
  plant: string;
  line: string;
  machine: string;
  firmware_version: string;
  status: DeviceStatus;
  alarm_state: AlarmState;
  last_seen_at: string | null;
  open_events_count: number;
  latest_telemetry: TelemetryPointResponse | null;
}

export interface HealthScoreResponse {
  score: number;
  confidence: number;
  min_confidence: number;
  contributing_factors: string[];
  missing_inputs: string[];
  label?: string;
}

export interface MotorDetailResponse extends MotorListItemResponse {
  motor_profile: MotorProfileResponse;
  health_score?: HealthScoreResponse | null;
}

export interface TelemetryPageResponse {
  device_id: string;
  downsample?: string | null;
  items: TelemetryPointResponse[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface EventResponse {
  id: number;
  device_id: string;
  ts: string;
  category: EventCategory;
  severity: EventSeverity;
  code: string;
  message: string;
  details: Record<string, unknown>;
  cleared_at: string | null;
  acknowledged_by: number | null;
  acknowledged_at: string | null;
  reset_by: number | null;
  reset_at: string | null;
}

export interface EventPageResponse {
  items: EventResponse[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface EventActionRequest {
  note?: string | null;
}

export interface ProfileUpdateRequest {
  motor_type?: "single_phase" | "three_phase" | null;
  rated_voltage_v?: number | null;
  rated_current_a?: number | null;
  rated_frequency_hz?: number | null;
  rated_speed_rpm?: number | null;
  pole_count?: number | null;
  duty_class?: string | null;
  thresholds?: Partial<Record<MeasurementKey, ThresholdEntrySchema>> | null;
  thresholds_label?: string | null;
}

export interface CreateUserRequest {
  username: string;
  password: string;
  role: UserRole;
  is_active?: boolean;
  permitted_device_ids?: string[] | null;
}

export interface UpdateUserRequest {
  role?: UserRole | null;
  is_active?: boolean | null;
  password?: string | null;
  all_devices_access?: boolean | null;
  permitted_device_ids?: string[] | null;
}

export interface UserListResponse {
  items: UserSummary[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface AuditLogResponse {
  id: number;
  ts: string;
  user_id: number | null;
  action: string;
  target: string;
  details: Record<string, unknown>;
}

export interface AuditLogPageResponse {
  items: AuditLogResponse[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface HealthResponse {
  status: string;
  database: string;
  advisory_only: boolean;
}

export interface ApiErrorDetail {
  code: string;
  message: string;
  details?: unknown;
}

export interface ApiErrorEnvelope {
  error: ApiErrorDetail;
}

export interface ValidationErrorItem {
  loc: Array<string | number>;
  msg: string;
  type: string;
}

export interface HTTPValidationError {
  detail?: ValidationErrorItem[];
}

export interface ListMotorsParams {
  status?: DeviceStatus | null;
  alarm_state?: AlarmState | null;
  plant?: string | null;
  limit?: number;
  offset?: number;
}

export interface GetMotorTelemetryParams {
  from?: string | null;
  to?: string | null;
  limit?: number | null;
  offset?: number;
  downsample?: DownsampleInterval | null;
  order?: SortOrder;
}

export interface ListEventsParams {
  device_id?: string | null;
  category?: EventCategory | null;
  severity?: EventSeverity | null;
  open_only?: boolean;
  limit?: number;
  offset?: number;
}

export interface ListUsersParams {
  limit?: number;
  offset?: number;
}

export interface ListAuditLogsParams {
  user_id?: number | null;
  action?: string | null;
  limit?: number;
  offset?: number;
}

export interface SseConnectedPayload {
  status: string;
  advisory_only: boolean;
  device_filter: string | null;
}

export interface SseTelemetryPayload {
  id?: number | null;
  device_id: string;
  ts: string;
  state: MotorState;
  alarm_state: AlarmState;
  measurements: TelemetryMeasurements;
}

export interface SseEventPayload extends EventResponse {
  transition: SseEventTransition;
}
