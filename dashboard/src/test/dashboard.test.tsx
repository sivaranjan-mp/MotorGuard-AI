import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { MotorGuardApiClient } from "../api/client";
import { AuthContext, type AuthContextValue } from "../auth/useAuth";
import { AppShell } from "../components/AppShell";
import { MotorLivePage } from "../pages/MotorLivePage";
import { MotorsOverviewPage } from "../pages/MotorsOverviewPage";
import type {
  EventPageResponse,
  EventResponse,
  MotorDetailResponse,
  MotorListItemResponse,
  MotorProfileResponse,
  TelemetryPageResponse,
  UserRole,
  UserSummary,
} from "../types/api";

function makeUser(role: UserRole): UserSummary {
  return {
    id: role === "admin" ? 1 : role === "engineer" ? 2 : 3,
    username: `${role}_user`,
    role,
    is_active: true,
    all_devices_access: true,
    permitted_device_ids: [],
  };
}

function makeAuthValue(
  role: UserRole,
  apiClient: MotorGuardApiClient,
): AuthContextValue {
  return {
    status: "authenticated",
    user: makeUser(role),
    apiClient,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    getAccessToken: () => "test-access-token",
    refreshAccessToken: vi.fn(() => Promise.resolve("refreshed-access-token")),
  };
}

const BASE_PROFILE: MotorProfileResponse = {
  id: "MG-MOTOR-001",
  motor_type: "single_phase",
  rated_voltage_v: 230,
  rated_current_a: 4.5,
  rated_frequency_hz: 50,
  rated_speed_rpm: 1440,
  pole_count: 4,
  duty_class: "S1",
  thresholds: {
    temperature_c: { unit: "C", warn_max: 70, critical_max: 85 },
    rpm: { unit: "rpm", warn_min: 1360, warn_max: 1500 },
  },
  created_at: "2026-12-12T00:00:00Z",
};

describe("MotorsOverviewPage offline indicator and states", () => {
  it("renders motor cards with name, state, alarm_state, last seen, and offline indicator", async () => {
    const motors: MotorListItemResponse[] = [
      {
        device_id: "MG-DEV-001",
        motor_profile_id: "MG-MOTOR-001",
        name: "Coolant Pump A",
        plant: "Plant-1",
        line: "Line-A",
        machine: "Pump-1",
        firmware_version: "1.0.0",
        status: "online",
        alarm_state: "normal",
        last_seen_at: "2026-12-13T10:00:00Z",
        open_events_count: 0,
        latest_telemetry: {
          id: 1,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T10:00:00Z",
          state: "running",
          alarm_state: "normal",
          measurements: {},
          received_at: "2026-12-13T10:00:01Z",
          sample_count: 1,
        },
      },
      {
        device_id: "MG-DEV-002",
        motor_profile_id: "MG-MOTOR-002",
        name: "Conveyor Drive B",
        plant: "Plant-1",
        line: "Line-B",
        machine: "Drive-2",
        firmware_version: "1.0.0",
        status: "offline",
        alarm_state: "critical",
        last_seen_at: "2026-12-13T09:30:00Z",
        open_events_count: 2,
        latest_telemetry: {
          id: 2,
          device_id: "MG-DEV-002",
          ts: "2026-12-13T09:30:00Z",
          state: "tripped",
          alarm_state: "critical",
          measurements: {},
          received_at: "2026-12-13T09:30:01Z",
          sample_count: 1,
        },
      },
    ];

    const mockClient = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve(motors)),
    } as unknown as MotorGuardApiClient;

    render(
      <AuthContext.Provider value={makeAuthValue("operator", mockClient)}>
        <MemoryRouter initialEntries={["/motors"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/motors" element={<MotorsOverviewPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(await screen.findByText("Coolant Pump A")).toBeInTheDocument();
    expect(screen.getByText("Conveyor Drive B")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Monitoring is advisory. Motor protection is performed by independent hardware.",
      ),
    ).toBeInTheDocument();

    const offlineCard = screen.getByTestId("motor-card-MG-DEV-002");
    expect(
      within(offlineCard).getByTestId("offline-indicator-MG-DEV-002"),
    ).toHaveTextContent("Offline");
    expect(within(offlineCard).getByText("tripped")).toBeInTheDocument();
    expect(within(offlineCard).getByText("Critical")).toBeInTheDocument();

    const onlineCard = screen.getByTestId("motor-card-MG-DEV-001");
    expect(
      within(onlineCard).queryByTestId("offline-indicator-MG-DEV-001"),
    ).not.toBeInTheDocument();
    expect(within(onlineCard).getByText("Online")).toBeInTheDocument();
  });

  it("renders empty and error states on MotorsOverviewPage", async () => {
    const emptyClient = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve([])),
    } as unknown as MotorGuardApiClient;

    const { unmount } = render(
      <AuthContext.Provider value={makeAuthValue("operator", emptyClient)}>
        <MemoryRouter>
          <MotorsOverviewPage />
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(await screen.findByText("No motors available")).toBeInTheDocument();
    unmount();

    const errorClient = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.reject(new Error("Network failure"))),
    } as unknown as MotorGuardApiClient;

    render(
      <AuthContext.Provider value={makeAuthValue("operator", errorClient)}>
        <MemoryRouter>
          <MotorsOverviewPage />
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(
      await screen.findByText("Unable to load motors"),
    ).toBeInTheDocument();
  });
});

describe("MotorLivePage null-value display, sensor-fault panel, and role-based UI", () => {
  function buildLiveMockClient(
    motorDetail: MotorDetailResponse,
    eventsPage: EventPageResponse,
  ) {
    const telemetryPage: TelemetryPageResponse = {
      device_id: motorDetail.device_id,
      downsample: null,
      items: motorDetail.latest_telemetry ? [motorDetail.latest_telemetry] : [],
      total: motorDetail.latest_telemetry ? 1 : 0,
      limit: 30,
      offset: 0,
      has_more: false,
    };

    const baseEvent: EventResponse = eventsPage.items[0] ?? {
      id: 1,
      device_id: motorDetail.device_id,
      ts: "2026-12-13T10:00:00Z",
      category: "motor_fault",
      severity: "warning",
      code: "TEST",
      message: "Test event",
      details: {},
      cleared_at: null,
      acknowledged_by: null,
      acknowledged_at: null,
      reset_by: null,
      reset_at: null,
    };

    const acknowledgeEventMock = vi.fn((eventId: number) =>
      Promise.resolve({
        ...baseEvent,
        id: eventId,
        acknowledged_by: 3,
        acknowledged_at: "2026-12-13T10:05:00Z",
      }),
    );

    const recordEventResetMock = vi.fn((eventId: number) =>
      Promise.resolve({
        ...baseEvent,
        id: eventId,
        reset_by: 2,
        reset_at: "2026-12-13T10:06:00Z",
      }),
    );

    const client = {
      getBaseUrl: () => "",
      getMotor: vi.fn(() => Promise.resolve(motorDetail)),
      getMotorTelemetry: vi.fn(() => Promise.resolve(telemetryPage)),
      listEvents: vi.fn(() => Promise.resolve(eventsPage)),
      acknowledgeEvent: acknowledgeEventMock,
      recordEventReset: recordEventResetMock,
    } as unknown as MotorGuardApiClient;

    return { client, acknowledgeEventMock, recordEventResetMock };
  }

  it("displays 'no data' rather than 0 when telemetry values are null and renders Sensor status separately from Motor alarms", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-001"}\n\n',
        {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        },
      ),
    );

    const motorDetail: MotorDetailResponse = {
      device_id: "MG-DEV-001",
      motor_profile_id: "MG-MOTOR-001",
      name: "Coolant Pump A",
      plant: "Plant-1",
      line: "Line-A",
      machine: "Pump-1",
      firmware_version: "1.0.0",
      status: "online",
      alarm_state: "warning",
      last_seen_at: "2026-12-13T10:00:00Z",
      open_events_count: 2,
      motor_profile: BASE_PROFILE,
      latest_telemetry: {
        id: 10,
        device_id: "MG-DEV-001",
        ts: "2026-12-13T10:00:00Z",
        state: "running",
        alarm_state: "warning",
        received_at: "2026-12-13T10:00:01Z",
        sample_count: 1,
        measurements: {
          temperature_c: { value: null, unit: "C", status: "fault" },
          rpm: { value: 1440, unit: "rpm", status: "ok" },
          voltage_v: { value: 230.5, unit: "V", status: "ok" },
          current_a: { value: null, unit: "A", status: "missing" },
          frequency_hz: { value: 50.0, unit: "Hz", status: "ok" },
          vibration_rms_g: { value: 0.18, unit: "g", status: "ok" },
        },
      },
    };

    const eventsPage: EventPageResponse = {
      items: [
        {
          id: 101,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T10:00:00Z",
          category: "sensor_fault",
          severity: "warning",
          code: "SENSOR_FAULT_TEMPERATURE",
          message: "Temperature sensor open circuit",
          details: {},
          cleared_at: null,
          acknowledged_by: null,
          acknowledged_at: null,
          reset_by: null,
          reset_at: null,
        },
        {
          id: 102,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T09:59:00Z",
          category: "motor_fault",
          severity: "warning",
          code: "OVERCURRENT_WARN",
          message: "Motor current exceeded warning threshold",
          details: {},
          cleared_at: null,
          acknowledged_by: null,
          acknowledged_at: null,
          reset_by: null,
          reset_at: null,
        },
      ],
      total: 2,
      limit: 100,
      offset: 0,
      has_more: false,
    };

    const { client } = buildLiveMockClient(motorDetail, eventsPage);

    render(
      <AuthContext.Provider value={makeAuthValue("engineer", client)}>
        <MemoryRouter initialEntries={["/motors/MG-DEV-001"]}>
          <Routes>
            <Route path="/motors/:deviceId" element={<MotorLivePage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const tempTile = await screen.findByTestId("metric-tile-temperature_c");
    expect(within(tempTile).getByText("no data")).toBeInTheDocument();
    expect(within(tempTile).queryByText("0")).not.toBeInTheDocument();
    expect(within(tempTile).getByText("C")).toBeInTheDocument();

    const currentTile = screen.getByTestId("metric-tile-current_a");
    expect(within(currentTile).getByText("no data")).toBeInTheDocument();
    expect(within(currentTile).getByText("A")).toBeInTheDocument();

    const rpmTile = screen.getByTestId("metric-tile-rpm");
    expect(within(rpmTile).getByText("1440")).toBeInTheDocument();
    expect(within(rpmTile).getByText("rpm")).toBeInTheDocument();

    const sensorPanel = screen.getByTestId("sensor-status-panel");
    const motorAlarmsPanel = screen.getByTestId("motor-alarms-panel");

    expect(
      within(sensorPanel).getByText("Sensor status"),
    ).toBeInTheDocument();
    expect(
      within(sensorPanel).getByText("Temperature sensor open circuit"),
    ).toBeInTheDocument();
    expect(
      within(sensorPanel).queryByText(
        "Motor current exceeded warning threshold",
      ),
    ).not.toBeInTheDocument();

    expect(
      within(motorAlarmsPanel).getByText("Motor Alarms"),
    ).toBeInTheDocument();
    expect(
      within(motorAlarmsPanel).getByText(
        "Motor current exceeded warning threshold",
      ),
    ).toBeInTheDocument();
    expect(
      within(motorAlarmsPanel).queryByText("Temperature sensor open circuit"),
    ).not.toBeInTheDocument();
  });

  it("hides 'Record fault cleared' for operator role and shows it for engineer role", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-001"}\n\n',
        {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        },
      ),
    );

    const motorDetail: MotorDetailResponse = {
      device_id: "MG-DEV-001",
      motor_profile_id: "MG-MOTOR-001",
      name: "Coolant Pump A",
      plant: "Plant-1",
      line: "Line-A",
      machine: "Pump-1",
      firmware_version: "1.0.0",
      status: "online",
      alarm_state: "critical",
      last_seen_at: "2026-12-13T10:00:00Z",
      open_events_count: 1,
      motor_profile: BASE_PROFILE,
      latest_telemetry: {
        id: 11,
        device_id: "MG-DEV-001",
        ts: "2026-12-13T10:00:00Z",
        state: "tripped",
        alarm_state: "critical",
        received_at: "2026-12-13T10:00:01Z",
        sample_count: 1,
        measurements: {
          temperature_c: { value: 89.2, unit: "C", status: "ok" },
          rpm: { value: 0, unit: "rpm", status: "ok" },
        },
      },
    };

    const eventsPage: EventPageResponse = {
      items: [
        {
          id: 201,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T10:00:00Z",
          category: "motor_fault",
          severity: "critical",
          code: "OVERTEMP_CRITICAL",
          message: "Winding temperature exceeded critical limit",
          details: {},
          cleared_at: null,
          acknowledged_by: null,
          acknowledged_at: null,
          reset_by: null,
          reset_at: null,
        },
      ],
      total: 1,
      limit: 100,
      offset: 0,
      has_more: false,
    };

    const operatorMock = buildLiveMockClient(motorDetail, eventsPage);
    const { unmount } = render(
      <AuthContext.Provider
        value={makeAuthValue("operator", operatorMock.client)}
      >
        <MemoryRouter initialEntries={["/motors/MG-DEV-001"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/motors/:deviceId" element={<MotorLivePage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(
      await screen.findByText("Winding temperature exceeded critical limit"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("header-user-role")).toHaveTextContent(
      "Operator",
    );
    expect(
      screen.getByRole("button", { name: "Acknowledge" }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Record fault cleared" }),
    ).not.toBeInTheDocument();
    unmount();

    const engineerMock = buildLiveMockClient(motorDetail, eventsPage);
    const user = userEvent.setup();
    render(
      <AuthContext.Provider
        value={makeAuthValue("engineer", engineerMock.client)}
      >
        <MemoryRouter initialEntries={["/motors/MG-DEV-001"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/motors/:deviceId" element={<MotorLivePage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(
      await screen.findByText("Winding temperature exceeded critical limit"),
    ).toBeInTheDocument();
    expect(screen.getByTestId("header-user-role")).toHaveTextContent(
      "Engineer",
    );
    const resetBtn = screen.getByRole("button", {
      name: "Record fault cleared",
    });
    expect(resetBtn).toBeInTheDocument();

    await user.click(resetBtn);
    expect(engineerMock.recordEventResetMock).toHaveBeenCalledWith(201);
  });
});
