import { render, screen, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { MotorGuardApiClient } from "../api/client";
import { AuthContext, type AuthContextValue } from "../auth/useAuth";
import { MotorLivePage } from "../pages/MotorLivePage";
import type {
  EventPageResponse,
  MotorDetailResponse,
  TelemetryPageResponse,
} from "../types/api";

function makeAuth(apiClient: MotorGuardApiClient): AuthContextValue {
  return {
    status: "authenticated",
    user: {
      id: 1,
      username: "engineer_user",
      role: "engineer",
      is_active: true,
      all_devices_access: true,
      permitted_device_ids: [],
    },
    apiClient,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    getAccessToken: () => "jwt-token",
    refreshAccessToken: vi.fn(() => Promise.resolve("jwt-token-2")),
  };
}

function buildDetail(
  healthScore: MotorDetailResponse["health_score"],
): MotorDetailResponse {
  return {
    device_id: "MG-DEV-001",
    motor_profile_id: "MG-MOTOR-001",
    name: "Coolant Pump A",
    plant: "Plant-1",
    line: "Line-A",
    machine: "Pump-1",
    firmware_version: "1.0.0",
    status: "online",
    alarm_state: "normal",
    last_seen_at: "2026-12-14T08:00:00Z",
    open_events_count: 0,
    motor_profile: {
      id: "MG-MOTOR-001",
      motor_type: "single_phase",
      rated_voltage_v: 230,
      rated_current_a: 4.5,
      rated_frequency_hz: 50,
      rated_speed_rpm: 1440,
      pole_count: 4,
      duty_class: "S1",
      thresholds: {},
      created_at: "2026-12-12T00:00:00Z",
    },
    latest_telemetry: {
      id: 1,
      device_id: "MG-DEV-001",
      ts: "2026-12-14T08:00:00Z",
      state: "running",
      alarm_state: "normal",
      measurements: {
        temperature_c: { value: 42.5, unit: "C", status: "ok" },
      },
      received_at: "2026-12-14T08:00:01Z",
      sample_count: 1,
    },
    health_score: healthScore,
  };
}

function mockClientFor(detail: MotorDetailResponse): MotorGuardApiClient {
  const telemetryPage: TelemetryPageResponse = {
    device_id: detail.device_id,
    downsample: null,
    items: detail.latest_telemetry ? [detail.latest_telemetry] : [],
    total: 1,
    limit: 30,
    offset: 0,
    has_more: false,
  };
  const eventsPage: EventPageResponse = {
    items: [],
    total: 0,
    limit: 100,
    offset: 0,
    has_more: false,
  };
  return {
    getBaseUrl: () => "",
    getMotor: vi.fn(() => Promise.resolve(detail)),
    getMotorTelemetry: vi.fn(() => Promise.resolve(telemetryPage)),
    listEvents: vi.fn(() => Promise.resolve(eventsPage)),
  } as unknown as MotorGuardApiClient;
}

describe("MotorLivePage Motor Health Score card", () => {
  it("displays 'insufficient data' instead of a number when confidence is below minimum", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-001"}\n\n',
        { status: 200, headers: { "Content-Type": "text/event-stream" } },
      ),
    );

    const detail = buildDetail({
      score: 96.4,
      confidence: 0.3,
      min_confidence: 0.5,
      contributing_factors: [],
      missing_inputs: ["vibration", "current"],
      label: "decision-support indicator",
    });

    render(
      <AuthContext.Provider value={makeAuth(mockClientFor(detail))}>
        <MemoryRouter initialEntries={["/motors/MG-DEV-001"]}>
          <Routes>
            <Route path="/motors/:deviceId" element={<MotorLivePage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const card = await screen.findByTestId("health-score-card");
    expect(
      within(card).getByText(/decision-support indicator.*not a diagnosis/i),
    ).toBeInTheDocument();
    expect(within(card).getByTestId("health-score-value")).toHaveTextContent(
      "insufficient data",
    );
    expect(within(card).queryByText("96.4")).not.toBeInTheDocument();
    expect(within(card).getByText("vibration")).toBeInTheDocument();
  });

  it("displays computed score, confidence, and contributing factors when confidence meets minimum", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-001"}\n\n',
        { status: 200, headers: { "Content-Type": "text/event-stream" } },
      ),
    );

    const detail = buildDetail({
      score: 74.5,
      confidence: 0.88,
      min_confidence: 0.5,
      contributing_factors: ["temperature deviation 0.55 (warning)"],
      missing_inputs: [],
      label: "decision-support indicator",
    });

    render(
      <AuthContext.Provider value={makeAuth(mockClientFor(detail))}>
        <MemoryRouter initialEntries={["/motors/MG-DEV-001"]}>
          <Routes>
            <Route path="/motors/:deviceId" element={<MotorLivePage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const card = await screen.findByTestId("health-score-card");
    expect(within(card).getByTestId("health-score-value")).toHaveTextContent(
      "74.5 / 100",
    );
    expect(
      within(card).getByTestId("health-score-confidence"),
    ).toHaveTextContent("Confidence: 88% (min 50%)");
    expect(
      within(card).getByText("temperature deviation 0.55 (warning)"),
    ).toBeInTheDocument();
  });
});
