import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { StateNotice } from "../components/StateNotice";
import type {
  DownsampleInterval,
  EventResponse,
  MotorDetailResponse,
  MotorListItemResponse,
  TelemetryPointResponse,
  ThresholdEntrySchema,
} from "../types/api";
import type { MeasurementKey } from "../types/telemetry";
import { MEASUREMENT_LABELS, formatShortTime } from "../utils/formatters";

type TimeRangeKey = "1h" | "24h" | "7d";
type LoadState = "loading" | "ready" | "error";

const RANGE_CONFIG: Readonly<
  Record<
    TimeRangeKey,
    { label: string; hours: number; downsample: DownsampleInterval; limit: number }
  >
> = {
  "1h": { label: "1 hour (1m downsample)", hours: 1, downsample: "1m", limit: 100 },
  "24h": { label: "24 hours (15m downsample)", hours: 24, downsample: "15m", limit: 100 },
  "7d": { label: "7 days (1h downsample)", hours: 24 * 7, downsample: "1h", limit: 100 },
};

const SINGLE_PHASE_KEYS: MeasurementKey[] = [
  "temperature_c",
  "rpm",
  "frequency_hz",
  "voltage_v",
  "current_a",
  "vibration_rms_g",
  "vibration_peak_g",
  "vibration_crest_factor",
  "vibration_kurtosis",
];

const THREE_PHASE_KEYS: MeasurementKey[] = [
  "temperature_c",
  "rpm",
  "frequency_hz",
  "voltage_v_l1",
  "voltage_v_l2",
  "voltage_v_l3",
  "current_a_l1",
  "current_a_l2",
  "current_a_l3",
  "vibration_rms_g",
  "vibration_peak_g",
  "vibration_crest_factor",
  "vibration_kurtosis",
];

function extractThreshold(
  thresholds: Record<string, unknown>,
  key: MeasurementKey,
): ThresholdEntrySchema | null {
  const raw = thresholds[key];
  if (typeof raw !== "object" || raw === null) {
    return null;
  }
  const obj = raw as Record<string, unknown>;
  return {
    unit: typeof obj.unit === "string" ? (obj.unit as ThresholdEntrySchema["unit"]) : "",
    warn_min: typeof obj.warn_min === "number" ? obj.warn_min : null,
    warn_max: typeof obj.warn_max === "number" ? obj.warn_max : null,
    critical_min: typeof obj.critical_min === "number" ? obj.critical_min : null,
    critical_max: typeof obj.critical_max === "number" ? obj.critical_max : null,
  };
}

function eventMatchesChannel(ev: EventResponse, key: MeasurementKey): boolean {
  const detailsChannel = ev.details.channel;
  if (typeof detailsChannel === "string") {
    return detailsChannel === key;
  }
  const normalizedCode = ev.code.toLowerCase();
  if (normalizedCode.includes(key.toLowerCase())) {
    return true;
  }
  const baseToken = key.split("_")[0] ?? key;
  return normalizedCode.includes(baseToken.toLowerCase());
}

function formatAxisLabel(iso: string, range: TimeRangeKey): string {
  if (range === "1h") {
    return formatShortTime(iso);
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  if (range === "24h") {
    return d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
  });
}

interface FaultSpan {
  x1: string;
  x2: string;
}

export function HistoryPage() {
  const { apiClient } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  const [motors, setMotors] = useState<MotorListItemResponse[]>([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState<string>(
    () => searchParams.get("device_id") ?? "",
  );
  const [rangeKey, setRangeKey] = useState<TimeRangeKey>("1h");

  const [motorDetail, setMotorDetail] = useState<MotorDetailResponse | null>(null);
  const [points, setPoints] = useState<TelemetryPointResponse[]>([]);
  const [sensorEvents, setSensorEvents] = useState<EventResponse[]>([]);
  const [downsampleUsed, setDownsampleUsed] = useState<string | null>(null);

  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void apiClient
      .listMotors(undefined, controller.signal)
      .then((list) => {
        if (controller.signal.aborted) {
          return;
        }
        setMotors(list);
        if (!selectedDeviceId && list[0]) {
          setSelectedDeviceId(list[0].device_id);
        } else if (list.length === 0) {
          setLoadState("ready");
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load motors for history.",
        );
        setLoadState("error");
      });
    return () => {
      controller.abort();
    };
  }, [apiClient, selectedDeviceId]);

  const loadHistory = useCallback(
    async (signal?: AbortSignal) => {
      if (!selectedDeviceId) {
        return;
      }
      setLoadState("loading");
      setErrorMessage(null);
      const cfg = RANGE_CONFIG[rangeKey];
      const now = new Date();
      const fromDate = new Date(now.getTime() - cfg.hours * 3600 * 1000);

      try {
        const [detail, firstPage, eventsPage] = await Promise.all([
          apiClient.getMotor(selectedDeviceId, signal),
          apiClient.getMotorTelemetry(
            selectedDeviceId,
            {
              from: fromDate.toISOString(),
              to: now.toISOString(),
              downsample: cfg.downsample,
              limit: cfg.limit,
              order: "asc",
            },
            signal,
          ),
          apiClient.listEvents(
            {
              device_id: selectedDeviceId,
              category: "sensor_fault",
              open_only: false,
              limit: 100,
            },
            signal,
          ),
        ]);

        const allPoints = [...firstPage.items];
        let nextOffset = firstPage.offset + firstPage.items.length;
        let hasMore = firstPage.has_more;
        while (hasMore && allPoints.length < 500 && !signal?.aborted) {
          const nextPage = await apiClient.getMotorTelemetry(
            selectedDeviceId,
            {
              from: fromDate.toISOString(),
              to: now.toISOString(),
              downsample: cfg.downsample,
              limit: cfg.limit,
              offset: nextOffset,
              order: "asc",
            },
            signal,
          );
          if (nextPage.items.length === 0) {
            break;
          }
          allPoints.push(...nextPage.items);
          nextOffset += nextPage.items.length;
          hasMore = nextPage.has_more;
        }

        if (signal?.aborted) {
          return;
        }
        setMotorDetail(detail);
        setPoints(allPoints);
        setDownsampleUsed(firstPage.downsample ?? cfg.downsample);
        setSensorEvents(eventsPage.items);
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load telemetry history.",
        );
        setLoadState("error");
      }
    },
    [apiClient, selectedDeviceId, rangeKey],
  );

  useEffect(() => {
    if (!selectedDeviceId) {
      return;
    }
    const controller = new AbortController();
    void loadHistory(controller.signal);
    return () => {
      controller.abort();
    };
  }, [selectedDeviceId, loadHistory]);

  const channelKeys = useMemo<MeasurementKey[]>(() => {
    const base =
      motorDetail?.motor_profile.motor_type === "three_phase"
        ? THREE_PHASE_KEYS
        : SINGLE_PHASE_KEYS;
    const extras = new Set<MeasurementKey>(base);
    for (const pt of points) {
      for (const k of Object.keys(pt.measurements) as MeasurementKey[]) {
        extras.add(k);
      }
    }
    return Array.from(extras);
  }, [motorDetail, points]);

  return (
    <section className="page-section" aria-labelledby="history-page-heading">
      <div className="page-header">
        <div>
          <h1 id="history-page-heading">Telemetry History</h1>
          <p className="page-subtitle">
            Downsampled time-series with motor profile thresholds and shaded
            sensor-fault windows.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          disabled={!selectedDeviceId || loadState === "loading"}
          onClick={() => {
            void loadHistory();
          }}
        >
          Refresh
        </button>
      </div>

      <div className="filter-bar">
        <div className="form-field">
          <label htmlFor="history-device-select">Motor</label>
          <select
            id="history-device-select"
            value={selectedDeviceId}
            onChange={(e) => {
              const next = e.target.value;
              setSelectedDeviceId(next);
              setSearchParams(next ? { device_id: next } : {});
            }}
          >
            {motors.length === 0 ? (
              <option value="">No motors available</option>
            ) : null}
            {motors.map((m) => (
              <option key={m.device_id} value={m.device_id}>
                {m.device_id} — {m.name}
              </option>
            ))}
          </select>
        </div>

        <div className="form-field">
          <span className="field-group-label">Time range</span>
          <div className="range-buttons" role="group" aria-label="Time range">
            {(["1h", "24h", "7d"] as TimeRangeKey[]).map((key) => (
              <button
                key={key}
                type="button"
                className={`btn btn-chip ${
                  rangeKey === key ? "btn-chip--active" : ""
                }`}
                aria-pressed={rangeKey === key}
                onClick={() => {
                  setRangeKey(key);
                }}
              >
                {key}
              </button>
            ))}
          </div>
        </div>

        {downsampleUsed ? (
          <div className="history-meta-pill">
            API Downsample: <strong>{downsampleUsed}</strong>
          </div>
        ) : null}
      </div>

      <div className="history-legend" aria-label="Chart legend">
        <span className="legend-item">
          <span className="legend-swatch legend-swatch--series" /> Measured
          average
        </span>
        <span className="legend-item">
          <span className="legend-swatch legend-swatch--warn" /> Warning
          threshold
        </span>
        <span className="legend-item">
          <span className="legend-swatch legend-swatch--crit" /> Critical
          threshold
        </span>
        <span className="legend-item">
          <span className="legend-swatch legend-swatch--fault" /> Sensor-fault
          period
        </span>
      </div>

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading telemetry history"
          message="Fetching downsampled series, profile thresholds, and sensor-fault intervals..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load history"
          message={errorMessage ?? "History query failed."}
          onRetry={() => {
            void loadHistory();
          }}
        />
      ) : null}

      {loadState === "ready" && motors.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No permitted motors"
          message="No motors are available to query history for this account."
        />
      ) : null}

      {loadState === "ready" && motors.length > 0 && points.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No telemetry in selected window"
          message={`No samples were recorded for ${selectedDeviceId} during the last ${rangeKey}.`}
        />
      ) : null}

      {loadState === "ready" && points.length > 0 && motorDetail ? (
        <div className="history-grid">
          {channelKeys.map((key) => {
            const threshold = extractThreshold(
              motorDetail.motor_profile.thresholds,
              key,
            );
            const matchingEvents = sensorEvents.filter((ev) =>
              eventMatchesChannel(ev, key),
            );

            const series = points.map((pt, index) => {
              const reading = pt.measurements[key];
              const ptMs = new Date(pt.ts).getTime();
              const eventFault = matchingEvents.some((ev) => {
                const startMs = new Date(ev.ts).getTime();
                const endMs = ev.cleared_at
                  ? new Date(ev.cleared_at).getTime()
                  : Date.now();
                return (
                  !Number.isNaN(ptMs) &&
                  !Number.isNaN(startMs) &&
                  ptMs >= startMs &&
                  ptMs <= endMs
                );
              });
              const isFaulted =
                reading?.status === "fault" ||
                reading?.status === "missing" ||
                eventFault;

              return {
                label: `${formatAxisLabel(pt.ts, rangeKey)} #${String(index + 1)}`,
                displayTime: formatAxisLabel(pt.ts, rangeKey),
                value:
                  reading &&
                  reading.value !== null &&
                  Number.isFinite(reading.value)
                    ? reading.value
                    : null,
                unit: reading?.unit ?? threshold?.unit ?? "",
                isFaulted,
              };
            });

            const faultSpans: FaultSpan[] = [];
            let spanStart: string | null = null;
            let spanEnd: string | null = null;
            for (const row of series) {
              if (row.isFaulted) {
                if (spanStart === null) {
                  spanStart = row.label;
                }
                spanEnd = row.label;
              } else if (spanStart !== null && spanEnd !== null) {
                faultSpans.push({ x1: spanStart, x2: spanEnd });
                spanStart = null;
                spanEnd = null;
              }
            }
            if (spanStart !== null && spanEnd !== null) {
              faultSpans.push({ x1: spanStart, x2: spanEnd });
            }

            const unit =
              series.find((s) => s.unit)?.unit ?? threshold?.unit ?? "";
            const hasAnyNumeric = series.some((s) => s.value !== null);

            return (
              <article
                key={key}
                className="panel"
                data-testid={`history-chart-${key}`}
              >
                <div className="panel-header">
                  <div>
                    <h2>
                      {MEASUREMENT_LABELS[key]}
                      {unit ? ` (${unit})` : ""}
                    </h2>
                    <p className="panel-subtitle">
                      <code>{key}</code>
                      {faultSpans.length > 0
                        ? ` · ${String(faultSpans.length)} sensor-fault period(s)`
                        : ""}
                    </p>
                  </div>
                </div>

                {!hasAnyNumeric && faultSpans.length === 0 ? (
                  <StateNotice
                    variant="empty"
                    title="No data for channel"
                    message="No numeric readings or sensor faults recorded in this window."
                  />
                ) : (
                  <div className="chart-wrapper">
                    <ResponsiveContainer width="100%" height={220}>
                      <LineChart
                        data={series}
                        margin={{ top: 10, right: 16, bottom: 4, left: 4 }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis
                          dataKey="label"
                          tickFormatter={(val: string) =>
                            val.replace(/\s+#\d+$/, "")
                          }
                          tick={{ fontSize: 11, fill: "#475569" }}
                          minTickGap={24}
                        />
                        <YAxis
                          tick={{ fontSize: 11, fill: "#475569" }}
                          width={54}
                          domain={["auto", "auto"]}
                        />
                        <Tooltip />

                        {faultSpans.map((span, idx) => (
                          <ReferenceArea
                            key={`${key}-fault-${String(idx)}`}
                            x1={span.x1}
                            x2={span.x2}
                            fill="#ede9fe"
                            fillOpacity={0.8}
                            stroke="#7c3aed"
                            strokeOpacity={0.55}
                            ifOverflow="extendDomain"
                          />
                        ))}

                        {threshold?.warn_max != null ? (
                          <ReferenceLine
                            y={threshold.warn_max}
                            stroke="#d97706"
                            strokeDasharray="5 5"
                            label={{
                              value: `Warn max ${String(threshold.warn_max)}`,
                              fill: "#92400e",
                              fontSize: 11,
                              position: "insideTopRight",
                            }}
                          />
                        ) : null}

                        {threshold?.warn_min != null ? (
                          <ReferenceLine
                            y={threshold.warn_min}
                            stroke="#d97706"
                            strokeDasharray="5 5"
                            label={{
                              value: `Warn min ${String(threshold.warn_min)}`,
                              fill: "#92400e",
                              fontSize: 11,
                              position: "insideBottomRight",
                            }}
                          />
                        ) : null}

                        {threshold?.critical_max != null ? (
                          <ReferenceLine
                            y={threshold.critical_max}
                            stroke="#dc2626"
                            strokeDasharray="3 3"
                            label={{
                              value: `Crit max ${String(threshold.critical_max)}`,
                              fill: "#991b1b",
                              fontSize: 11,
                              position: "insideTopLeft",
                            }}
                          />
                        ) : null}

                        {threshold?.critical_min != null ? (
                          <ReferenceLine
                            y={threshold.critical_min}
                            stroke="#dc2626"
                            strokeDasharray="3 3"
                            label={{
                              value: `Crit min ${String(threshold.critical_min)}`,
                              fill: "#991b1b",
                              fontSize: 11,
                              position: "insideBottomLeft",
                            }}
                          />
                        ) : null}

                        <Line
                          type="monotone"
                          dataKey="value"
                          name={`${MEASUREMENT_LABELS[key]}${unit ? ` (${unit})` : ""}`}
                          stroke="#1d4ed8"
                          strokeWidth={2}
                          dot={false}
                          connectNulls={false}
                          isAnimationActive={false}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </article>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
