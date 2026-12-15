import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { getAccessTokenFromMemory } from "../auth/tokenStorage";
import type {
  EventPageResponse,
  MotorDetailResponse,
  MotorListItemResponse,
  TelemetryPageResponse,
  TokenResponse,
} from "../types/api";

describe("Authentication, token storage, protected routes, and live SSE updates", () => {
  it("redirects unauthenticated users to /login, logs in, keeps access token in memory, and loads motors", async () => {
    const tokenResponse: TokenResponse = {
      access_token: "mem-access-jwt",
      refresh_token: "sess-refresh-jwt",
      token_type: "bearer",
      expires_in: 900,
      user: {
        id: 10,
        username: "eng1",
        role: "engineer",
        is_active: true,
        all_devices_access: true,
        permitted_device_ids: [],
      },
    };

    const motors: MotorListItemResponse[] = [
      {
        device_id: "MG-DEV-001",
        motor_profile_id: "MG-MOTOR-001",
        name: "Primary Blower",
        plant: "Plant-1",
        line: "Line-1",
        machine: "Blower-1",
        firmware_version: "1.0.0",
        status: "online",
        alarm_state: "normal",
        last_seen_at: "2026-12-13T10:00:00Z",
        open_events_count: 0,
        latest_telemetry: null,
      },
    ];

    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation((input) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith("/api/v1/auth/login")) {
          return Promise.resolve(
            new Response(JSON.stringify(tokenResponse), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        if (url.endsWith("/api/v1/motors")) {
          return Promise.resolve(
            new Response(JSON.stringify(motors), {
              status: 200,
              headers: { "Content-Type": "application/json" },
            }),
          );
        }
        return Promise.resolve(
          new Response(JSON.stringify({}), { status: 404 }),
        );
      });

    const user = userEvent.setup();
    render(
      <AuthProvider baseUrl="http://localhost:8000">
        <MemoryRouter initialEntries={["/motors"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    );

    // Redirected to LoginPage
    expect(
      await screen.findByRole("heading", { name: "MotorGuard AI" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Monitoring is advisory. Motor protection is performed by independent hardware.",
      ),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Username"), "eng1");
    await user.type(screen.getByLabelText("Password"), "strong-pass-123");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Primary Blower")).toBeInTheDocument();
    expect(screen.getByTestId("header-username")).toHaveTextContent("eng1");
    expect(screen.getByTestId("header-user-role")).toHaveTextContent(
      "Engineer",
    );

    // Verify token storage strategy: access token in memory, refresh token in sessionStorage, nothing in localStorage
    expect(getAccessTokenFromMemory()).toBe("mem-access-jwt");
    expect(window.sessionStorage.getItem("motorguard.refresh_token")).toBe(
      "sess-refresh-jwt",
    );
    expect(window.localStorage.length).toBe(0);
    expect(fetchMock).toHaveBeenCalled();
  });

  it("hydrates session from refresh token and updates live telemetry via SSE", async () => {
    window.sessionStorage.setItem("motorguard.refresh_token", "old-refresh");

    const refreshedResponse: TokenResponse = {
      access_token: "fresh-access-jwt",
      refresh_token: "rotated-refresh-jwt",
      token_type: "bearer",
      expires_in: 900,
      user: {
        id: 10,
        username: "op1",
        role: "operator",
        is_active: true,
        all_devices_access: true,
        permitted_device_ids: [],
      },
    };

    const motorDetail: MotorDetailResponse = {
      device_id: "MG-DEV-002",
      motor_profile_id: "MG-MOTOR-002",
      name: "Three-Phase Mixer",
      plant: "Plant-1",
      line: "Line-2",
      machine: "Mixer-2",
      firmware_version: "1.0.0",
      status: "online",
      alarm_state: "normal",
      last_seen_at: "2026-12-13T10:00:00Z",
      open_events_count: 0,
      motor_profile: {
        id: "MG-MOTOR-002",
        motor_type: "three_phase",
        rated_voltage_v: 400,
        rated_current_a: 11.5,
        rated_frequency_hz: 50,
        rated_speed_rpm: 1470,
        pole_count: 4,
        duty_class: "S1",
        thresholds: {},
        created_at: "2026-12-12T00:00:00Z",
      },
      latest_telemetry: {
        id: 1,
        device_id: "MG-DEV-002",
        ts: "2026-12-13T10:00:00Z",
        state: "running",
        alarm_state: "normal",
        received_at: "2026-12-13T10:00:01Z",
        sample_count: 1,
        measurements: {
          temperature_c: { value: 45.0, unit: "C", status: "ok" },
          rpm: { value: 1470, unit: "rpm", status: "ok" },
          voltage_v_l1: { value: 400.0, unit: "V", status: "ok" },
          voltage_v_l2: { value: 399.5, unit: "V", status: "ok" },
          voltage_v_l3: { value: 400.2, unit: "V", status: "ok" },
          current_a_l1: { value: 10.1, unit: "A", status: "ok" },
          current_a_l2: { value: 10.2, unit: "A", status: "ok" },
          current_a_l3: { value: 10.0, unit: "A", status: "ok" },
          frequency_hz: { value: 50.0, unit: "Hz", status: "ok" },
          vibration_rms_g: { value: 0.15, unit: "g", status: "ok" },
        },
      },
    };

    const telemetryPage: TelemetryPageResponse = {
      device_id: "MG-DEV-002",
      downsample: null,
      items: motorDetail.latest_telemetry ? [motorDetail.latest_telemetry] : [],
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

    const encoder = new TextEncoder();
    const sseStream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-002"}\n\n',
          ),
        );
        controller.enqueue(
          encoder.encode(
            'event: telemetry\ndata: {"id":2,"device_id":"MG-DEV-002","ts":"2026-12-13T10:00:05Z","state":"running","alarm_state":"warning","measurements":{"temperature_c":{"value":73.4,"unit":"C","status":"ok"},"rpm":{"value":1465,"unit":"rpm","status":"ok"},"voltage_v_l1":{"value":401.0,"unit":"V","status":"ok"},"voltage_v_l2":{"value":null,"unit":"V","status":"fault"},"voltage_v_l3":{"value":399.0,"unit":"V","status":"ok"},"current_a_l1":{"value":11.5,"unit":"A","status":"ok"},"current_a_l2":{"value":11.4,"unit":"A","status":"ok"},"current_a_l3":{"value":11.6,"unit":"A","status":"ok"},"frequency_hz":{"value":50.0,"unit":"Hz","status":"ok"},"vibration_rms_g":{"value":0.22,"unit":"g","status":"ok"}}}\n\n',
          ),
        );
      },
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url;
      if (url.endsWith("/api/v1/auth/refresh")) {
        return Promise.resolve(
          new Response(JSON.stringify(refreshedResponse), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.endsWith("/api/v1/motors/MG-DEV-002")) {
        return Promise.resolve(
          new Response(JSON.stringify(motorDetail), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/v1/motors/MG-DEV-002/telemetry")) {
        return Promise.resolve(
          new Response(JSON.stringify(telemetryPage), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/v1/events")) {
        return Promise.resolve(
          new Response(JSON.stringify(eventsPage), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      if (url.includes("/api/v1/stream")) {
        return Promise.resolve(
          new Response(sseStream, {
            status: 200,
            headers: { "Content-Type": "text/event-stream" },
          }),
        );
      }
      return Promise.resolve(new Response("{}", { status: 404 }));
    });

    render(
      <AuthProvider baseUrl="http://localhost:8000">
        <MemoryRouter initialEntries={["/motors/MG-DEV-002"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    );

    expect(
      await screen.findByRole("heading", { name: "Three-Phase Mixer" }),
    ).toBeInTheDocument();

    // Live SSE payload updated temperature to 73.4 and L2 voltage to "no data"
    const tempTile = await screen.findByTestId("metric-tile-temperature_c");
    await vi.waitFor(() => {
      expect(within(tempTile).getByText("73.4")).toBeInTheDocument();
    });

    expect(screen.getByTestId("metric-value-voltage_v_l2")).toHaveTextContent(
      "no data",
    );
    expect(screen.getByTestId("sse-status")).toHaveTextContent("SSE Live");
    expect(window.sessionStorage.getItem("motorguard.refresh_token")).toBe(
      "rotated-refresh-jwt",
    );
  });
});
