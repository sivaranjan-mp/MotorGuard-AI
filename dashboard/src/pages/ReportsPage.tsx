import { useEffect, useState, type FormEvent } from "react";
import { ApiClientError } from "../api/client";
import {
  fetchMotorTelemetryCsv,
  triggerBlobDownload,
} from "../api/reports";
import { useAuth } from "../auth/useAuth";
import { StateNotice } from "../components/StateNotice";
import type { MotorListItemResponse } from "../types/api";

type LoadState = "loading" | "ready" | "error";

function toLocalDateTimeInput(date: Date): string {
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${String(date.getFullYear())}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function ReportsPage() {
  const { apiClient, getAccessToken, refreshAccessToken } = useAuth();

  const [motors, setMotors] = useState<MotorListItemResponse[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState("");
  const [fromLocal, setFromLocal] = useState(() =>
    toLocalDateTimeInput(new Date(Date.now() - 24 * 3600 * 1000)),
  );
  const [toLocal, setToLocal] = useState(() =>
    toLocalDateTimeInput(new Date()),
  );
  const [limit, setLimit] = useState("1000");

  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoadState("loading");
    void apiClient
      .listMotors(undefined, controller.signal)
      .then((list) => {
        if (controller.signal.aborted) {
          return;
        }
        setMotors(list);
        if (list[0]) {
          setSelectedDeviceId(list[0].device_id);
        }
        setLoadState("ready");
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setLoadError(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load motors for export.",
        );
        setLoadState("error");
      });

    return () => {
      controller.abort();
    };
  }, [apiClient]);

  const applyPresetHours = (hours: number) => {
    const now = new Date();
    setFromLocal(toLocalDateTimeInput(new Date(now.getTime() - hours * 3600 * 1000)));
    setToLocal(toLocalDateTimeInput(now));
    setDownloadError(null);
    setStatusMessage(null);
  };

  const fromDate = fromLocal ? new Date(fromLocal) : null;
  const toDate = toLocal ? new Date(toLocal) : null;
  const parsedLimit = Number(limit);

  let rangeValidationError: string | null = null;
  if (
    fromDate &&
    toDate &&
    !Number.isNaN(fromDate.getTime()) &&
    !Number.isNaN(toDate.getTime()) &&
    fromDate.getTime() > toDate.getTime()
  ) {
    rangeValidationError = "'From' timestamp must be before or equal to 'To' timestamp.";
  } else if (
    !Number.isInteger(parsedLimit) ||
    parsedLimit < 1 ||
    parsedLimit > 10000
  ) {
    rangeValidationError = "Row limit must be an integer between 1 and 10000.";
  }

  const handleDownload = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!selectedDeviceId || rangeValidationError) {
      return;
    }
    setDownloading(true);
    setDownloadError(null);
    setStatusMessage(null);

    try {
      const fromIso =
        fromDate && !Number.isNaN(fromDate.getTime())
          ? fromDate.toISOString()
          : null;
      const toIso =
        toDate && !Number.isNaN(toDate.getTime())
          ? toDate.toISOString()
          : null;

      const { blob, filename } = await fetchMotorTelemetryCsv({
        baseUrl: apiClient.getBaseUrl(),
        deviceId: selectedDeviceId,
        fromIso,
        toIso,
        limit: parsedLimit,
        getAccessToken,
        refreshAccessToken,
      });

      triggerBlobDownload(blob, filename);
      setStatusMessage(`Downloaded ${filename}.`);
    } catch (err: unknown) {
      setDownloadError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to download CSV telemetry report.",
      );
    } finally {
      setDownloading(false);
    }
  };

  return (
    <section className="page-section" aria-labelledby="reports-heading">
      <div className="page-header">
        <div>
          <h1 id="reports-heading">Telemetry CSV Reports</h1>
          <p className="page-subtitle">
            Export telemetry history and channel statuses as CSV for permitted
            motors.
          </p>
        </div>
      </div>

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading motors"
          message="Preparing available motors for CSV export..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load motors"
          message={loadError ?? "Could not fetch motors."}
        />
      ) : null}

      {loadState === "ready" && motors.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No motors available"
          message="No permitted motors are available for telemetry export."
        />
      ) : null}

      {loadState === "ready" && motors.length > 0 ? (
        <form
          className="panel report-form"
          onSubmit={(e) => {
            void handleDownload(e);
          }}
        >
          <div className="report-presets">
            <span className="field-group-label">Quick date presets:</span>
            <button
              type="button"
              className="btn btn-chip"
              onClick={() => {
                applyPresetHours(1);
              }}
            >
              Last 1h
            </button>
            <button
              type="button"
              className="btn btn-chip"
              onClick={() => {
                applyPresetHours(24);
              }}
            >
              Last 24h
            </button>
            <button
              type="button"
              className="btn btn-chip"
              onClick={() => {
                applyPresetHours(24 * 7);
              }}
            >
              Last 7d
            </button>
          </div>

          <div className="nameplate-grid">
            <div className="form-field">
              <label htmlFor="report-device">Motor</label>
              <select
                id="report-device"
                value={selectedDeviceId}
                onChange={(e) => {
                  setSelectedDeviceId(e.target.value);
                }}
              >
                {motors.map((m) => (
                  <option key={m.device_id} value={m.device_id}>
                    {m.device_id} — {m.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="form-field">
              <label htmlFor="report-from">From (local time)</label>
              <input
                id="report-from"
                type="datetime-local"
                value={fromLocal}
                onChange={(e) => {
                  setFromLocal(e.target.value);
                }}
              />
            </div>

            <div className="form-field">
              <label htmlFor="report-to">To (local time)</label>
              <input
                id="report-to"
                type="datetime-local"
                value={toLocal}
                onChange={(e) => {
                  setToLocal(e.target.value);
                }}
              />
            </div>

            <div className="form-field">
              <label htmlFor="report-limit">Max rows (1-10000)</label>
              <input
                id="report-limit"
                type="number"
                min={1}
                max={10000}
                value={limit}
                onChange={(e) => {
                  setLimit(e.target.value);
                }}
              />
            </div>
          </div>

          {rangeValidationError ? (
            <div className="alert alert-error" role="alert">
              {rangeValidationError}
            </div>
          ) : null}

          {downloadError ? (
            <div className="alert alert-error" role="alert">
              <strong>Export failed:</strong> {downloadError}
            </div>
          ) : null}

          {statusMessage ? (
            <div className="alert alert-success" role="status">
              {statusMessage}
            </div>
          ) : null}

          <div className="form-submit-row">
            <button
              type="submit"
              className="btn btn-primary"
              disabled={
                downloading || !selectedDeviceId || rangeValidationError !== null
              }
            >
              {downloading ? "Exporting CSV..." : "Download CSV"}
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
