import type {
  SseConnectedPayload,
  SseEventPayload,
  SseTelemetryPayload,
} from "../types/api";
import { resolveApiBaseUrl } from "./client";

export type StreamConnectionState =
  | "connecting"
  | "connected"
  | "reconnecting"
  | "disconnected"
  | "error";

export interface StreamHandlers {
  onStatusChange: (
    state: StreamConnectionState,
    details?: { attempt: number; errorMessage?: string },
  ) => void;
  onConnected?: (payload: SseConnectedPayload) => void;
  onTelemetry: (payload: SseTelemetryPayload) => void;
  onEvent?: (payload: SseEventPayload) => void;
}

export interface StreamOptions {
  baseUrl?: string;
  deviceId?: string;
  getAccessToken: () => string | null;
  refreshAccessToken: () => Promise<string | null>;
  onAuthFailure?: () => void;
  fetchImpl?: typeof fetch;
  initialRetryDelayMs?: number;
  maxRetryDelayMs?: number;
}

export interface StreamController {
  reconnectNow: () => void;
  close: () => void;
}

interface ParsedFrame {
  eventName: string;
  data: string;
}

export function parseSseFrames(
  buffer: string,
): { frames: ParsedFrame[]; remainder: string } {
  const normalized = buffer.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const frames: ParsedFrame[] = [];

  for (const block of blocks) {
    if (!block.trim()) {
      continue;
    }
    let eventName = "message";
    const dataLines: string[] = [];

    for (const line of block.split("\n")) {
      if (line.startsWith(":")) {
        continue;
      }
      if (line.startsWith("event:")) {
        eventName = line.slice("event:".length).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice("data:".length).trimStart());
      }
    }

    if (dataLines.length > 0) {
      frames.push({ eventName, data: dataLines.join("\n") });
    }
  }

  return { frames, remainder };
}

/**
 * Connects to GET /api/v1/stream via fetch ReadableStream so Bearer JWT auth
 * headers can be sent (native EventSource does not support Authorization headers).
 */
export function connectTelemetryStream(
  options: StreamOptions,
  handlers: StreamHandlers,
): StreamController {
  const baseUrl = resolveApiBaseUrl(options.baseUrl);
  const fetchFn = options.fetchImpl ?? ((...args) => fetch(...args));
  const initialDelay = options.initialRetryDelayMs ?? 1000;
  const maxDelay = options.maxRetryDelayMs ?? 30_000;

  let closed = false;
  let attempt = 0;
  let retryTimer: ReturnType<typeof setTimeout> | null = null;
  let activeAbort: AbortController | null = null;

  const clearTimer = (): void => {
    if (retryTimer !== null) {
      clearTimeout(retryTimer);
      retryTimer = null;
    }
  };

  const scheduleReconnect = (errorMessage?: string): void => {
    if (closed) {
      return;
    }
    attempt += 1;
    const delay = Math.min(initialDelay * 2 ** (attempt - 1), maxDelay);
    handlers.onStatusChange("reconnecting", { attempt, errorMessage });
    clearTimer();
    retryTimer = setTimeout(() => {
      void startStream();
    }, delay);
  };

  const dispatchFrame = (frame: ParsedFrame): void => {
    let parsed: unknown;
    try {
      parsed = JSON.parse(frame.data) as unknown;
    } catch {
      return;
    }

    if (frame.eventName === "connected") {
      handlers.onConnected?.(parsed as SseConnectedPayload);
      return;
    }
    if (frame.eventName === "telemetry") {
      handlers.onTelemetry(parsed as SseTelemetryPayload);
      return;
    }
    if (frame.eventName === "event") {
      handlers.onEvent?.(parsed as SseEventPayload);
    }
  };

  const startStream = async (): Promise<void> => {
    if (closed) {
      return;
    }
    clearTimer();
    activeAbort?.abort();
    const controller = new AbortController();
    activeAbort = controller;

    handlers.onStatusChange(attempt === 0 ? "connecting" : "reconnecting", {
      attempt,
    });

    const query = options.deviceId
      ? `?device_id=${encodeURIComponent(options.deviceId)}`
      : "";
    const url = `${baseUrl}/api/v1/stream${query}`;

    try {
      let token = options.getAccessToken();
      if (!token) {
        token = await options.refreshAccessToken();
      }
      if (!token) {
        handlers.onStatusChange("error", {
          attempt,
          errorMessage: "Authentication required for live stream.",
        });
        options.onAuthFailure?.();
        return;
      }

      const executeFetch = (bearer: string): Promise<Response> =>
        fetchFn(url, {
          method: "GET",
          headers: {
            Accept: "text/event-stream",
            Authorization: `Bearer ${bearer}`,
          },
          signal: controller.signal,
        });

      let response = await executeFetch(token);
      if (response.status === 401) {
        const refreshed = await options.refreshAccessToken();
        if (refreshed) {
          response = await executeFetch(refreshed);
        } else {
          handlers.onStatusChange("error", {
            attempt,
            errorMessage: "Session expired.",
          });
          options.onAuthFailure?.();
          return;
        }
      }

      if (!response.ok || !response.body) {
        if (response.status === 403 || response.status === 404) {
          handlers.onStatusChange("error", {
            attempt,
            errorMessage: `Live stream unavailable (${String(response.status)}).`,
          });
          return;
        }
        scheduleReconnect(`Stream error (${String(response.status)})`);
        return;
      }

      attempt = 0;
      handlers.onStatusChange("connected", { attempt: 0 });

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (!controller.signal.aborted) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        const { frames, remainder } = parseSseFrames(buffer);
        buffer = remainder;
        for (const frame of frames) {
          dispatchFrame(frame);
        }
      }

      if (!controller.signal.aborted) {
        scheduleReconnect("Stream ended by server");
      }
    } catch (err: unknown) {
      if (controller.signal.aborted) {
        return;
      }
      const message =
        err instanceof Error ? err.message : "Live stream connection lost";
      scheduleReconnect(message);
    }
  };

  void startStream();

  return {
    reconnectNow: () => {
      if (closed) {
        return;
      }
      attempt = 0;
      clearTimer();
      void startStream();
    },
    close: () => {
      closed = true;
      clearTimer();
      activeAbort?.abort();
      handlers.onStatusChange("disconnected", { attempt: 0 });
    },
  };
}
