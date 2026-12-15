import type {
  ApiErrorEnvelope,
  AuditLogPageResponse,
  CreateUserRequest,
  EventActionRequest,
  EventPageResponse,
  EventResponse,
  GetMotorTelemetryParams,
  HTTPValidationError,
  HealthResponse,
  ListAuditLogsParams,
  ListEventsParams,
  ListMotorsParams,
  ListUsersParams,
  LoginRequest,
  LogoutRequest,
  MotorDetailResponse,
  MotorListItemResponse,
  MotorProfileResponse,
  ProfileUpdateRequest,
  RefreshRequest,
  TelemetryPageResponse,
  TokenResponse,
  UpdateUserRequest,
  UserListResponse,
  UserSummary,
} from "../types/api";

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: unknown;

  constructor(
    status: number,
    code: string,
    message: string,
    details?: unknown,
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export interface ApiAuthAdapter {
  getAccessToken: () => string | null;
  refreshAccessToken: () => Promise<string | null>;
  onAuthFailure?: () => void;
}

export interface ApiClientOptions {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  auth?: ApiAuthAdapter;
}

type QueryValue = string | number | boolean | null | undefined;

function buildQuery(params?: object): string {
  if (!params) {
    return "";
  }
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(
    params as Record<string, QueryValue>,
  )) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function parseErrorBody(
  status: number,
  body: unknown,
): ApiClientError {
  if (isRecord(body) && isRecord(body.error)) {
    const envelope = body as unknown as ApiErrorEnvelope;
    return new ApiClientError(
      status,
      typeof envelope.error.code === "string"
        ? envelope.error.code
        : `http_${String(status)}`,
      typeof envelope.error.message === "string"
        ? envelope.error.message
        : `Request failed with status ${String(status)}`,
      envelope.error.details,
    );
  }
  if (isRecord(body) && Array.isArray(body.detail)) {
    const validation = body as unknown as HTTPValidationError;
    const firstMsg = validation.detail?.[0]?.msg;
    return new ApiClientError(
      status,
      "validation_error",
      typeof firstMsg === "string" ? firstMsg : "Request validation failed",
      validation.detail,
    );
  }
  return new ApiClientError(
    status,
    `http_${String(status)}`,
    `Request failed with status ${String(status)}`,
    body,
  );
}

export function resolveApiBaseUrl(explicitBaseUrl?: string): string {
  if (explicitBaseUrl !== undefined) {
    return explicitBaseUrl.replace(/\/+$/, "");
  }
  const runtimeConfig =
    typeof window !== "undefined" ? window.__MOTORGUARD_CONFIG__ : undefined;
  if (typeof runtimeConfig?.apiBaseUrl === "string") {
    return runtimeConfig.apiBaseUrl.replace(/\/+$/, "");
  }
  const envUrl = import.meta.env.VITE_API_BASE_URL as string | undefined;
  return (envUrl ?? "").replace(/\/+$/, "");
}

export class MotorGuardApiClient {
  private readonly baseUrl: string;
  private readonly fetchFn: typeof fetch;
  private readonly auth?: ApiAuthAdapter;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = resolveApiBaseUrl(options.baseUrl);
    this.fetchFn = options.fetchImpl ?? ((...args) => fetch(...args));
    this.auth = options.auth;
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  private async request<TResponse>(
    method: "GET" | "POST" | "PUT" | "PATCH",
    path: string,
    options?: {
      body?: unknown;
      requiresAuth?: boolean;
      retryOnUnauthorized?: boolean;
      signal?: AbortSignal;
    },
  ): Promise<TResponse> {
    const requiresAuth = options?.requiresAuth ?? true;
    const retryOnUnauthorized = options?.retryOnUnauthorized ?? requiresAuth;

    const execute = async (tokenOverride?: string | null): Promise<Response> => {
      const headers = new Headers();
      headers.set("Accept", "application/json");
      if (options?.body !== undefined) {
        headers.set("Content-Type", "application/json");
      }
      if (requiresAuth) {
        const token = tokenOverride ?? this.auth?.getAccessToken() ?? null;
        if (token) {
          headers.set("Authorization", `Bearer ${token}`);
        }
      }

      return this.fetchFn(`${this.baseUrl}${path}`, {
        method,
        headers,
        body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
        signal: options?.signal,
      });
    };

    let response = await execute();

    if (response.status === 401 && retryOnUnauthorized && this.auth) {
      const refreshedToken = await this.auth.refreshAccessToken();
      if (refreshedToken) {
        response = await execute(refreshedToken);
      } else {
        this.auth.onAuthFailure?.();
      }
    }

    const contentType = response.headers.get("content-type") ?? "";
    const isJson = contentType.includes("application/json");
    let parsedBody: unknown = null;
    if (isJson) {
      parsedBody = (await response.json()) as unknown;
    } else {
      const text = await response.text();
      parsedBody = text.length > 0 ? text : null;
    }

    if (!response.ok) {
      throw parseErrorBody(response.status, parsedBody);
    }

    return parsedBody as TResponse;
  }

  // Auth
  login(payload: LoginRequest, signal?: AbortSignal): Promise<TokenResponse> {
    return this.request<TokenResponse>("POST", "/api/v1/auth/login", {
      body: payload,
      requiresAuth: false,
      retryOnUnauthorized: false,
      signal,
    });
  }

  refresh(payload: RefreshRequest, signal?: AbortSignal): Promise<TokenResponse> {
    return this.request<TokenResponse>("POST", "/api/v1/auth/refresh", {
      body: payload,
      requiresAuth: false,
      retryOnUnauthorized: false,
      signal,
    });
  }

  logout(
    payload?: LogoutRequest | null,
    signal?: AbortSignal,
  ): Promise<Record<string, boolean>> {
    return this.request<Record<string, boolean>>("POST", "/api/v1/auth/logout", {
      body: payload ?? undefined,
      requiresAuth: true,
      retryOnUnauthorized: false,
      signal,
    });
  }

  getMe(signal?: AbortSignal): Promise<UserSummary> {
    return this.request<UserSummary>("GET", "/api/v1/auth/me", { signal });
  }

  // Motors & telemetry
  listMotors(
    params?: ListMotorsParams,
    signal?: AbortSignal,
  ): Promise<MotorListItemResponse[]> {
    return this.request<MotorListItemResponse[]>(
      "GET",
      `/api/v1/motors${buildQuery(params)}`,
      { signal },
    );
  }

  getMotor(
    deviceId: string,
    signal?: AbortSignal,
  ): Promise<MotorDetailResponse> {
    return this.request<MotorDetailResponse>(
      "GET",
      `/api/v1/motors/${encodeURIComponent(deviceId)}`,
      { signal },
    );
  }

  getMotorTelemetry(
    deviceId: string,
    params?: GetMotorTelemetryParams,
    signal?: AbortSignal,
  ): Promise<TelemetryPageResponse> {
    return this.request<TelemetryPageResponse>(
      "GET",
      `/api/v1/motors/${encodeURIComponent(deviceId)}/telemetry${buildQuery(params)}`,
      { signal },
    );
  }

  // Events
  listEvents(
    params?: ListEventsParams,
    signal?: AbortSignal,
  ): Promise<EventPageResponse> {
    return this.request<EventPageResponse>(
      "GET",
      `/api/v1/events${buildQuery(params)}`,
      { signal },
    );
  }

  acknowledgeEvent(
    eventId: number,
    payload?: EventActionRequest | null,
    signal?: AbortSignal,
  ): Promise<EventResponse> {
    return this.request<EventResponse>(
      "POST",
      `/api/v1/events/${String(eventId)}/acknowledge`,
      { body: payload ?? undefined, signal },
    );
  }

  recordEventReset(
    eventId: number,
    payload?: EventActionRequest | null,
    signal?: AbortSignal,
  ): Promise<EventResponse> {
    return this.request<EventResponse>(
      "POST",
      `/api/v1/events/${String(eventId)}/reset-record`,
      { body: payload ?? undefined, signal },
    );
  }

  // Profiles
  listProfiles(signal?: AbortSignal): Promise<MotorProfileResponse[]> {
    return this.request<MotorProfileResponse[]>("GET", "/api/v1/profiles", {
      signal,
    });
  }

  getProfile(
    profileId: string,
    signal?: AbortSignal,
  ): Promise<MotorProfileResponse> {
    return this.request<MotorProfileResponse>(
      "GET",
      `/api/v1/profiles/${encodeURIComponent(profileId)}`,
      { signal },
    );
  }

  updateProfile(
    profileId: string,
    payload: ProfileUpdateRequest,
    signal?: AbortSignal,
  ): Promise<MotorProfileResponse> {
    return this.request<MotorProfileResponse>(
      "PUT",
      `/api/v1/profiles/${encodeURIComponent(profileId)}`,
      { body: payload, signal },
    );
  }

  // Users (admin only)
  listUsers(
    params?: ListUsersParams,
    signal?: AbortSignal,
  ): Promise<UserListResponse> {
    return this.request<UserListResponse>(
      "GET",
      `/api/v1/users${buildQuery(params)}`,
      { signal },
    );
  }

  createUser(
    payload: CreateUserRequest,
    signal?: AbortSignal,
  ): Promise<UserSummary> {
    return this.request<UserSummary>("POST", "/api/v1/users", {
      body: payload,
      signal,
    });
  }

  getUser(userId: number, signal?: AbortSignal): Promise<UserSummary> {
    return this.request<UserSummary>(
      "GET",
      `/api/v1/users/${String(userId)}`,
      { signal },
    );
  }

  updateUser(
    userId: number,
    payload: UpdateUserRequest,
    signal?: AbortSignal,
  ): Promise<UserSummary> {
    return this.request<UserSummary>(
      "PATCH",
      `/api/v1/users/${String(userId)}`,
      { body: payload, signal },
    );
  }

  // Audit logs (admin only)
  listAuditLogs(
    params?: ListAuditLogsParams,
    signal?: AbortSignal,
  ): Promise<AuditLogPageResponse> {
    return this.request<AuditLogPageResponse>(
      "GET",
      `/api/v1/audit-logs${buildQuery(params)}`,
      { signal },
    );
  }

  // Health
  getHealth(signal?: AbortSignal): Promise<HealthResponse> {
    return this.request<HealthResponse>("GET", "/api/v1/health", {
      requiresAuth: false,
      retryOnUnauthorized: false,
      signal,
    });
  }
}
