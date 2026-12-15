import { ApiClientError, resolveApiBaseUrl } from "./client";
import type { ApiErrorEnvelope } from "../types/api";

export interface DownloadCsvOptions {
  baseUrl?: string;
  deviceId: string;
  fromIso?: string | null;
  toIso?: string | null;
  limit?: number;
  getAccessToken: () => string | null;
  refreshAccessToken: () => Promise<string | null>;
  onAuthFailure?: () => void;
  fetchImpl?: typeof fetch;
}

export async function fetchMotorTelemetryCsv(
  options: DownloadCsvOptions,
): Promise<{ blob: Blob; filename: string }> {
  const baseUrl = resolveApiBaseUrl(options.baseUrl);
  const fetchFn = options.fetchImpl ?? ((...args) => fetch(...args));

  const query = new URLSearchParams();
  if (options.fromIso) {
    query.set("from", options.fromIso);
  }
  if (options.toIso) {
    query.set("to", options.toIso);
  }
  if (options.limit !== undefined) {
    query.set("limit", String(options.limit));
  }
  const qs = query.toString();
  const url = `${baseUrl}/api/v1/reports/motors/${encodeURIComponent(options.deviceId)}.csv${qs ? `?${qs}` : ""}`;

  const execute = (token: string | null): Promise<Response> => {
    const headers = new Headers();
    headers.set("Accept", "text/csv");
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
    return fetchFn(url, { method: "GET", headers });
  };

  let response = await execute(options.getAccessToken());
  if (response.status === 401) {
    const refreshed = await options.refreshAccessToken();
    if (refreshed) {
      response = await execute(refreshed);
    } else {
      options.onAuthFailure?.();
    }
  }

  if (!response.ok) {
    let message = `CSV export failed (${String(response.status)})`;
    let code = `http_${String(response.status)}`;
    try {
      const parsed = (await response.json()) as Partial<ApiErrorEnvelope>;
      if (parsed.error?.message) {
        message = parsed.error.message;
      }
      if (parsed.error?.code) {
        code = parsed.error.code;
      }
    } catch {
      // Ignore non-JSON error body
    }
    throw new ApiClientError(response.status, code, message);
  }

  const disposition = response.headers.get("content-disposition") ?? "";
  const match = /filename="?([^"]+)"?/i.exec(disposition);
  const filename = match?.[1] ?? `${options.deviceId}-telemetry.csv`;
  const blob = await response.blob();
  return { blob, filename };
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(objectUrl);
}
