import { describe, expect, it, vi } from "vitest";
import { ApiClientError, MotorGuardApiClient, resolveApiBaseUrl } from "../api/client";
import { connectTelemetryStream, parseSseFrames } from "../api/sse";
import type { SseTelemetryPayload } from "../types/api";

describe("MotorGuardApiClient and SSE parser", () => {
  it("retries once after refreshing an expired access token on 401", async () => {
    let accessToken: string | null = "expired-token";
    const refreshMock = vi.fn(() => {
      accessToken = "fresh-token";
      return Promise.resolve(accessToken);
    });

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: { code: "token_expired", message: "Expired" },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify([]), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const client = new MotorGuardApiClient({
      baseUrl: "http://localhost:8000",
      fetchImpl: fetchMock,
      auth: {
        getAccessToken: () => accessToken,
        refreshAccessToken: refreshMock,
      },
    });

    const motors = await client.listMotors();
    expect(motors).toEqual([]);
    expect(refreshMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("throws typed ApiClientError for backend error envelopes", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          error: {
            code: "insufficient_permissions",
            message: "You do not have permission to perform this action",
          },
        }),
        { status: 403, headers: { "Content-Type": "application/json" } },
      ),
    );

    const client = new MotorGuardApiClient({
      baseUrl: "http://localhost:8000",
      fetchImpl: fetchMock,
      auth: {
        getAccessToken: () => "operator-token",
        refreshAccessToken: () => Promise.resolve(null),
      },
    });

    await expect(client.recordEventReset(1)).rejects.toMatchObject({
      name: "ApiClientError",
      status: 403,
      code: "insufficient_permissions",
    } satisfies Partial<ApiClientError>);
  });

  it("parses SSE frames across chunk boundaries and dispatches telemetry", async () => {
    const { frames, remainder } = parseSseFrames(
      ": keepalive\n\nevent: telemetry\ndata: {\"device_id\":\"MG-DEV-001\"}\n\nevent: event\ndata: {\"id\":1",
    );
    expect(frames).toHaveLength(1);
    expect(frames[0]?.eventName).toBe("telemetry");
    expect(remainder).toContain("event: event");

    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'event: connected\ndata: {"status":"connected","advisory_only":true,"device_filter":"MG-DEV-001"}\n\n',
          ),
        );
        controller.enqueue(
          encoder.encode(
            'event: telemetry\ndata: {"id":5,"device_id":"MG-DEV-001","ts":"2026-12-13T10:00:00Z","state":"running","alarm_state":"normal","measurements":{"temperature_c":{"value":44.2,"unit":"C","status":"ok"}}}\n\n',
          ),
        );
        controller.close();
      },
    });

    const received: SseTelemetryPayload[] = [];
    const statuses: string[] = [];

    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(stream, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const controller = connectTelemetryStream(
      {
        baseUrl: "http://localhost:8000",
        deviceId: "MG-DEV-001",
        getAccessToken: () => "token-123",
        refreshAccessToken: () => Promise.resolve(null),
        fetchImpl: fetchMock,
        initialRetryDelayMs: 5000,
      },
      {
        onStatusChange: (status) => {
          statuses.push(status);
        },
        onTelemetry: (payload) => {
          received.push(payload);
        },
      },
    );

    await vi.waitFor(() => {
      expect(received).toHaveLength(1);
    });
    expect(received[0]?.measurements.temperature_c?.value).toBe(44.2);
    expect(statuses).toContain("connected");
    controller.close();
  });

  it("reads runtime API base URL from window.__MOTORGUARD_CONFIG__", () => {
    const previous = window.__MOTORGUARD_CONFIG__;
    try {
      window.__MOTORGUARD_CONFIG__ = { apiBaseUrl: "http://192.168.137.1:8000/" };
      expect(resolveApiBaseUrl()).toBe("http://192.168.137.1:8000");

      window.__MOTORGUARD_CONFIG__ = { apiBaseUrl: "" };
      expect(resolveApiBaseUrl()).toBe("");
      expect(resolveApiBaseUrl("http://override.local/")).toBe("http://override.local");
    } finally {
      window.__MOTORGUARD_CONFIG__ = previous;
    }
  });
});
