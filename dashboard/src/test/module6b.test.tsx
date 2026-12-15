import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { MotorGuardApiClient } from "../api/client";
import { AuthContext, type AuthContextValue } from "../auth/useAuth";
import { AppShell } from "../components/AppShell";
import { EventsPage } from "../pages/EventsPage";
import { HistoryPage } from "../pages/HistoryPage";
import { ProfilesPage } from "../pages/ProfilesPage";
import { ReportsPage } from "../pages/ReportsPage";
import { UsersAdminPage } from "../pages/UsersAdminPage";
import type {
  EventPageResponse,
  EventResponse,
  MotorDetailResponse,
  MotorListItemResponse,
  MotorProfileResponse,
  TelemetryPageResponse,
  UserListResponse,
  UserRole,
  UserSummary,
} from "../types/api";
import { validateThresholdEntry } from "../utils/profileValidation";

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

function makeAuth(role: UserRole, apiClient: MotorGuardApiClient): AuthContextValue {
  return {
    status: "authenticated",
    user: makeUser(role),
    apiClient,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    getAccessToken: () => "jwt-token",
    refreshAccessToken: vi.fn(() => Promise.resolve("jwt-token-2")),
  };
}

const BASE_MOTOR: MotorListItemResponse = {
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
  open_events_count: 1,
  latest_telemetry: null,
};

const SAMPLE_MOTORS: MotorListItemResponse[] = [BASE_MOTOR];

const SAMPLE_PROFILE: MotorProfileResponse = {
  id: "MG-MOTOR-001",
  motor_type: "single_phase",
  rated_voltage_v: 230,
  rated_current_a: 4.5,
  rated_frequency_hz: 50,
  rated_speed_rpm: 1440,
  pole_count: 4,
  duty_class: "S1",
  thresholds: {
    label: "DEMO",
    temperature_c: {
      unit: "C",
      warn_min: null,
      warn_max: 70,
      critical_min: null,
      critical_max: 85,
    },
    rpm: {
      unit: "rpm",
      warn_min: 1360,
      warn_max: 1500,
      critical_min: 1280,
      critical_max: 1550,
    },
  },
  created_at: "2026-12-12T00:00:00Z",
};

describe("EventsPage filters and reset-record confirmation dialog", () => {
  it("applies device, category, severity, and open/closed filters and opens reset confirmation dialog", async () => {
    const sampleEvent: EventResponse = {
      id: 42,
      device_id: "MG-DEV-001",
      ts: "2026-12-13T10:00:00Z",
      category: "motor_fault",
      severity: "critical",
      code: "OVERTEMP_CRITICAL",
      message: "Winding temperature high",
      details: {},
      cleared_at: null,
      acknowledged_by: null,
      acknowledged_at: null,
      reset_by: null,
      reset_at: null,
    };

    const listEventsMock = vi.fn(() =>
      Promise.resolve<EventPageResponse>({
        items: [sampleEvent],
        total: 1,
        limit: 50,
        offset: 0,
        has_more: false,
      }),
    );

    const recordEventResetMock = vi.fn((eventId: number) =>
      Promise.resolve<EventResponse>({
        ...sampleEvent,
        id: eventId,
        reset_by: 2,
        reset_at: "2026-12-13T10:05:00Z",
      }),
    );

    const client = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve(SAMPLE_MOTORS)),
      listEvents: listEventsMock,
      acknowledgeEvent: vi.fn(),
      recordEventReset: recordEventResetMock,
    } as unknown as MotorGuardApiClient;

    const user = userEvent.setup();
    render(
      <AuthContext.Provider value={makeAuth("engineer", client)}>
        <MemoryRouter initialEntries={["/events"]}>
          <Routes>
            <Route path="/events" element={<EventsPage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(await screen.findByText("Winding temperature high")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Device"), "MG-DEV-001");
    await user.selectOptions(screen.getByLabelText("Category"), "sensor_fault");
    await user.selectOptions(screen.getByLabelText("Severity"), "critical");
    await user.selectOptions(screen.getByLabelText("Status"), "open");

    expect(listEventsMock).toHaveBeenLastCalledWith(
      {
        device_id: "MG-DEV-001",
        category: "sensor_fault",
        severity: "critical",
        open_only: true,
        limit: 50,
        offset: 0,
      },
      expect.any(AbortSignal),
    );

    // Trigger reset-record confirmation dialog
    await user.click(screen.getByRole("button", { name: "Record reset" }));

    const dialog = screen.getByRole("dialog");
    expect(
      within(dialog).getByText(
        /records a human confirmation.*does NOT control the motor/i,
      ),
    ).toBeInTheDocument();

    // Cancel first -> does not call API
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(recordEventResetMock).not.toHaveBeenCalled();

    // Open again, enter field note, confirm
    await user.click(screen.getByRole("button", { name: "Record reset" }));
    const confirmDialog = screen.getByRole("dialog");
    await user.type(
      within(confirmDialog).getByLabelText("Field verification note (optional)"),
      "Checked cooling fan in field",
    );
    await user.click(
      within(confirmDialog).getByRole("button", { name: "Confirm reset record" }),
    );

    expect(recordEventResetMock).toHaveBeenCalledWith(42, {
      note: "Checked cooling fan in field",
    });
  });
});

describe("ProfilesPage and backend-matching threshold validation", () => {
  it("validates warn inside critical bounds and hysteresis >= 0", () => {
    const invalidMax = validateThresholdEntry("temperature_c", {
      unit: "C",
      warn_min: "",
      warn_max: "90",
      critical_min: "",
      critical_max: "85",
      clear_min: "",
      clear_max: "",
      hysteresis: "",
      label: "",
    });
    expect(invalidMax.errors).toContain(
      "warn_max must be strictly less than critical_max",
    );

    const invalidMin = validateThresholdEntry("rpm", {
      unit: "rpm",
      warn_min: "1200",
      warn_max: "1500",
      critical_min: "1280",
      critical_max: "1550",
      clear_min: "",
      clear_max: "",
      hysteresis: "-1",
      label: "",
    });
    expect(invalidMin.errors).toContain(
      "warn_min must be strictly greater than critical_min",
    );
    expect(invalidMin.errors).toContain("hysteresis must be >= 0");
  });

  it("displays threshold validation errors in ProfilesPage and blocks saving until fixed", async () => {
    const updateProfileMock = vi.fn(() => Promise.resolve(SAMPLE_PROFILE));
    const client = {
      getBaseUrl: () => "",
      listProfiles: vi.fn(() => Promise.resolve([SAMPLE_PROFILE])),
      updateProfile: updateProfileMock,
    } as unknown as MotorGuardApiClient;

    const user = userEvent.setup();
    render(
      <AuthContext.Provider value={makeAuth("engineer", client)}>
        <MemoryRouter initialEntries={["/profiles"]}>
          <Routes>
            <Route path="/profiles" element={<ProfilesPage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const tempWarnInput = await screen.findByLabelText("temperature_c warn max");
    await user.clear(tempWarnInput);
    await user.type(tempWarnInput, "90");

    const errorList = screen.getByTestId("threshold-errors-temperature_c");
    expect(errorList).toHaveTextContent(
      "warn_max must be strictly less than critical_max",
    );
    const saveBtn = screen.getByRole("button", {
      name: "Save profile changes",
    });
    expect(saveBtn).toBeDisabled();

    // Fix warn_max back to 75 (< 85) and save
    await user.clear(tempWarnInput);
    await user.type(tempWarnInput, "75");
    expect(saveBtn).toBeEnabled();
    await user.click(saveBtn);

    expect(updateProfileMock).toHaveBeenCalledTimes(1);
    expect(
      await screen.findByText(/Saved profile MG-MOTOR-001/i),
    ).toBeInTheDocument();
  });
});

describe("HistoryPage, ReportsPage, UsersAdminPage, and role navigation", () => {
  it("queries downsampled telemetry across 1h, 24h, and 7d ranges with threshold and fault shading", async () => {
    const motorDetail: MotorDetailResponse = {
      ...BASE_MOTOR,
      motor_profile: SAMPLE_PROFILE,
    };

    const telemetryPage: TelemetryPageResponse = {
      device_id: "MG-DEV-001",
      downsample: "1m",
      items: [
        {
          id: null,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T10:00:00Z",
          state: "running",
          alarm_state: "normal",
          measurements: {
            temperature_c: { value: 52.3, unit: "C", status: "ok" },
            rpm: { value: 1440, unit: "rpm", status: "ok" },
          },
          received_at: null,
          sample_count: 5,
        },
        {
          id: null,
          device_id: "MG-DEV-001",
          ts: "2026-12-13T10:01:00Z",
          state: "running",
          alarm_state: "warning",
          measurements: {
            temperature_c: { value: null, unit: "C", status: "fault" },
            rpm: { value: 1435, unit: "rpm", status: "ok" },
          },
          received_at: null,
          sample_count: 5,
        },
      ],
      total: 2,
      limit: 100,
      offset: 0,
      has_more: false,
    };

    const getMotorTelemetryMock = vi.fn(() => Promise.resolve(telemetryPage));
    const client = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve(SAMPLE_MOTORS)),
      getMotor: vi.fn(() => Promise.resolve(motorDetail)),
      getMotorTelemetry: getMotorTelemetryMock,
      listEvents: vi.fn(() =>
        Promise.resolve<EventPageResponse>({
          items: [],
          total: 0,
          limit: 200,
          offset: 0,
          has_more: false,
        }),
      ),
    } as unknown as MotorGuardApiClient;

    const user = userEvent.setup();
    render(
      <AuthContext.Provider value={makeAuth("operator", client)}>
        <MemoryRouter initialEntries={["/history"]}>
          <Routes>
            <Route path="/history" element={<HistoryPage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const tempChart = await screen.findByTestId("history-chart-temperature_c");
    expect(tempChart).toHaveTextContent("1 sensor-fault period(s)");

    await user.click(screen.getByRole("button", { name: "24h" }));
    expect(getMotorTelemetryMock).toHaveBeenLastCalledWith(
      "MG-DEV-001",
      expect.objectContaining({ downsample: "15m", order: "asc" }),
      expect.any(AbortSignal),
    );

    await user.click(screen.getByRole("button", { name: "7d" }));
    expect(getMotorTelemetryMock).toHaveBeenLastCalledWith(
      "MG-DEV-001",
      expect.objectContaining({ downsample: "1h", order: "asc" }),
      expect.any(AbortSignal),
    );
  });

  it("renders CSV download button with date range validation on ReportsPage", async () => {
    const client = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve(SAMPLE_MOTORS)),
    } as unknown as MotorGuardApiClient;

    const user = userEvent.setup();
    render(
      <AuthContext.Provider value={makeAuth("operator", client)}>
        <MemoryRouter initialEntries={["/reports"]}>
          <Routes>
            <Route path="/reports" element={<ReportsPage />} />
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    const downloadBtn = await screen.findByRole("button", {
      name: "Download CSV",
    });
    expect(downloadBtn).toBeEnabled();

    const fromInput = screen.getByLabelText("From (local time)");
    const toInput = screen.getByLabelText("To (local time)");
    await user.clear(fromInput);
    await user.type(fromInput, "2026-12-13T12:00");
    await user.clear(toInput);
    await user.type(toInput, "2026-12-13T10:00");

    expect(
      screen.getByText(
        "'From' timestamp must be before or equal to 'To' timestamp.",
      ),
    ).toBeInTheDocument();
    expect(downloadBtn).toBeDisabled();
  });

  it("hides admin/profile nav items for operator and supports user creation on UsersAdminPage", async () => {
    const usersPage: UserListResponse = {
      items: [makeUser("admin"), makeUser("operator")],
      total: 2,
      limit: 200,
      offset: 0,
      has_more: false,
    };

    const createUserMock = vi.fn(() =>
      Promise.resolve<UserSummary>({
        id: 4,
        username: "new_op",
        role: "operator",
        is_active: true,
        all_devices_access: true,
        permitted_device_ids: [],
      }),
    );

    const client = {
      getBaseUrl: () => "",
      listMotors: vi.fn(() => Promise.resolve(SAMPLE_MOTORS)),
      listUsers: vi.fn(() => Promise.resolve(usersPage)),
      createUser: createUserMock,
      updateUser: vi.fn(),
    } as unknown as MotorGuardApiClient;

    const { unmount } = render(
      <AuthContext.Provider value={makeAuth("operator", client)}>
        <MemoryRouter initialEntries={["/reports"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/reports" element={<ReportsPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(await screen.findByRole("link", { name: "Events" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Motor Profiles" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "User Management" })).not.toBeInTheDocument();
    unmount();

    const user = userEvent.setup();
    render(
      <AuthContext.Provider value={makeAuth("admin", client)}>
        <MemoryRouter initialEntries={["/users"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/users" element={<UsersAdminPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </AuthContext.Provider>,
    );

    expect(await screen.findByRole("link", { name: "User Management" })).toBeInTheDocument();
    expect(screen.getByText("operator_user")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Username"), "new_op");
    await user.type(screen.getByLabelText("Password (min 8 chars)"), "PassWord123!");
    await user.click(screen.getByRole("button", { name: "Create user" }));

    expect(createUserMock).toHaveBeenCalledWith({
      username: "new_op",
      password: "PassWord123!",
      role: "operator",
      is_active: true,
      permitted_device_ids: null,
    });
    expect(await screen.findByText("Created user 'new_op'.")).toBeInTheDocument();
  });
});
