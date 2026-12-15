import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiClientError } from "../api/client";
import {
  connectTelemetryStream,
  type StreamConnectionState,
} from "../api/sse";
import { useAuth } from "../auth/useAuth";
import {
  canAcknowledgeEvents,
  canRecordFaultReset,
} from "../auth/permissions";
import { StateNotice } from "../components/StateNotice";
import type {
  EventResponse,
  MotorDetailResponse,
  SseEventPayload,
  SseTelemetryPayload,
  TelemetryPointResponse,
} from "../types/api";
import type {
  MeasurementKey,
  MeasurementReading,
  TelemetryMeasurements,
} from "../types/telemetry";
import {
  extractSensorStatuses,
  formatMeasurementValue,
  formatReadingWithUnit,
  formatShortTime,
  formatTimestamp,
} from "../utils/formatters";

type LoadState = "loading" | "ready" | "error";

const MAX_LIVE_POINTS = 60;
const DEFAULT_MIN_HEALTH_CONFIDENCE = 0.5;

type ChartMetricOption = {
  key: MeasurementKey;
  label: string;
  unitFallback: string;
};

function mergeLiveEvent(
  prev: EventResponse[],
  incoming: SseEventPayload,
): EventResponse[] {
  if (incoming.transition === "clear" || incoming.cleared_at !== null) {
    return prev.filter((item) => item.id !== incoming.id);
  }
  const idx = prev.findIndex((item) => item.id === incoming.id);
  const cleanEvent: EventResponse = {
    id: incoming.id,
    device_id: incoming.device_id,
    ts: incoming.ts,
    category: incoming.category,
    severity: incoming.severity,
    code: incoming.code,
    message: incoming.message,
    details: incoming.details,
    cleared_at: incoming.cleared_at,
    acknowledged_by: incoming.acknowledged_by,
    acknowledged_at: incoming.acknowledged_at,
    reset_by: incoming.reset_by,
    reset_at: incoming.reset_at,
  };
  if (idx >= 0) {
    const next = [...prev];
    next[idx] = cleanEvent;
    return next;
  }
  return [cleanEvent, ...prev];
}

function getStreamStatusLabel(
  status: StreamConnectionState,
  attempt: number,
): string {
  switch (status) {
    case "connected":
      return "SSE Live";
    case "connecting":
      return "SSE Connecting...";
    case "reconnecting":
      return `SSE Reconnecting (attempt ${String(attempt)})...`;
    case "error":
      return "SSE Error";
    case "disconnected":
      return "SSE Disconnected";
  }
}

interface MetricTileProps {
  title: string;
  reading: MeasurementReading | undefined;
  measurementKey: MeasurementKey;
  fallbackUnit?: string;
  warnMax?: number | null;
  criticalMax?: number | null;
}

function MetricTile({
  title,
  reading,
  measurementKey,
  fallbackUnit,
  warnMax,
  criticalMax,
}: MetricTileProps) {
  const formatted = formatReadingWithUnit(reading, measurementKey);
  const unitToShow = formatted.unitText || fallbackUnit || "";
  const isFaultOrMissing =
    reading?.status === "fault" || reading?.status === "missing";

  let fillRatio: number | null = null;
  let barTone = "ok";
  if (reading && reading.value !== null && Number.isFinite(reading.value)) {
    const scaleMax = criticalMax ?? (warnMax ? warnMax * 1.25 : null);
    if (scaleMax && scaleMax > 0) {
      fillRatio = Math.max(0, Math.min(100, (reading.value / scaleMax) * 100));
    }
    if (criticalMax != null && reading.value >= criticalMax) {
      barTone = "critical";
    } else if (warnMax != null && reading.value >= warnMax) {
      barTone = "warning";
    }
  }

  return (
    <div
      className={`metric-tile ${isFaultOrMissing ? "metric-tile--fault" : ""}`}
      data-testid={`metric-tile-${measurementKey}`}
    >
      <div className="metric-tile-header">
        <span className="metric-title">{title}</span>
        {isFaultOrMissing ? (
          <span className="sensor-mini-tag">
            {reading.status === "fault" ? "Sensor fault" : "Missing"}
          </span>
        ) : null}
      </div>

      <div className="metric-reading">
        <span
          className={`metric-value ${formatted.isNull ? "metric-value--nodata" : ""}`}
        >
          {formatted.valueText}
        </span>
        {unitToShow ? <span className="metric-unit">{unitToShow}</span> : null}
      </div>

      {fillRatio !== null ? (
        <div
          className="metric-gauge-track"
          aria-hidden="true"
        >
          <div
            className={`metric-gauge-fill metric-gauge-fill--${barTone}`}
            style={{ width: `${String(fillRatio)}%` }}
          />
        </div>
      ) : (
        <div className="metric-gauge-placeholder">
          {formatted.isNull ? "Awaiting valid sensor sample" : "Live sample"}
        </div>
      )}
    </div>
  );
}

interface MultiPhaseTileProps {
  title: string;
  phases: Array<{
    label: string;
    key: MeasurementKey;
    reading: MeasurementReading | undefined;
  }>;
  fallbackUnit: string;
}

function MultiPhaseTile({ title, phases, fallbackUnit }: MultiPhaseTileProps) {
  const hasFault = phases.some(
    (p) => p.reading?.status === "fault" || p.reading?.status === "missing",
  );

  return (
    <div
      className={`metric-tile ${hasFault ? "metric-tile--fault" : ""}`}
      data-testid={`metric-tile-${title.toLowerCase()}`}
    >
      <div className="metric-tile-header">
        <span className="metric-title">{title}</span>
        {hasFault ? <span className="sensor-mini-tag">Check phase</span> : null}
      </div>

      <div className="phase-grid">
        {phases.map((phase) => {
          const formatted = formatReadingWithUnit(phase.reading, phase.key);
          const unit = formatted.unitText || fallbackUnit;
          return (
            <div key={phase.key} className="phase-cell">
              <span className="phase-label">{phase.label}</span>
              <span
                className={`phase-value ${formatted.isNull ? "metric-value--nodata" : ""}`}
                data-testid={`metric-value-${phase.key}`}
              >
                {formatted.valueText}
                {!formatted.isNull && unit ? (
                  <span className="phase-unit"> {unit}</span>
                ) : null}
                {formatted.isNull && unit ? (
                  <span className="phase-unit"> ({unit})</span>
                ) : null}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function MotorLivePage() {
  const { deviceId = "" } = useParams<{ deviceId: string }>();
  const { apiClient, user, getAccessToken, refreshAccessToken } = useAuth();

  const [motor, setMotor] = useState<MotorDetailResponse | null>(null);
  const [history, setHistory] = useState<TelemetryPointResponse[]>([]);
  const [openEvents, setOpenEvents] = useState<EventResponse[]>([]);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const [streamState, setStreamState] =
    useState<StreamConnectionState>("connecting");
  const [streamAttempt, setStreamAttempt] = useState(0);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [streamReconnectTick, setStreamReconnectTick] = useState(0);

  const [actionError, setActionError] = useState<string | null>(null);
  const [busyEventId, setBusyEventId] = useState<number | null>(null);
  const [selectedChartKey, setSelectedChartKey] =
    useState<MeasurementKey>("temperature_c");
  const sseSampleCountRef = useRef(0);

  const loadInitialData = useCallback(
    async (signal?: AbortSignal) => {
      if (!deviceId) {
        setLoadState("error");
        setErrorMessage("Missing motor device identifier.");
        return;
      }
      setLoadState("loading");
      setErrorMessage(null);
      try {
        const [motorResp, telemetryResp, eventsResp] = await Promise.all([
          apiClient.getMotor(deviceId, signal),
          apiClient.getMotorTelemetry(
            deviceId,
            { limit: 30, order: "desc" },
            signal,
          ),
          apiClient.listEvents(
            { device_id: deviceId, open_only: true, limit: 100 },
            signal,
          ),
        ]);
        if (signal?.aborted) {
          return;
        }
        setMotor(motorResp);
        setHistory([...telemetryResp.items].reverse());
        setOpenEvents(eventsResp.items);
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        const message =
          err instanceof ApiClientError
            ? err.message
            : "Failed to load motor telemetry.";
        setErrorMessage(message);
        setLoadState("error");
      }
    },
    [apiClient, deviceId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadInitialData(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadInitialData]);

  useEffect(() => {
    if (loadState !== "ready" || !deviceId) {
      return;
    }

    const controller = connectTelemetryStream(
      {
        baseUrl: apiClient.getBaseUrl(),
        deviceId,
        getAccessToken,
        refreshAccessToken,
      },
      {
        onStatusChange: (nextStatus, details) => {
          setStreamState(nextStatus);
          setStreamAttempt(details?.attempt ?? 0);
          setStreamError(details?.errorMessage ?? null);
        },
        onTelemetry: (payload: SseTelemetryPayload) => {
          const point: TelemetryPointResponse = {
            id: payload.id ?? null,
            device_id: payload.device_id,
            ts: payload.ts,
            state: payload.state,
            alarm_state: payload.alarm_state,
            measurements: payload.measurements,
            received_at: payload.ts,
            sample_count: 1,
          };
          setMotor((prev) =>
            prev
              ? {
                  ...prev,
                  status: "online",
                  alarm_state: payload.alarm_state,
                  last_seen_at: payload.ts,
                  latest_telemetry: point,
                }
              : prev,
          );
          setHistory((prev) => [...prev, point].slice(-MAX_LIVE_POINTS));
          sseSampleCountRef.current += 1;
          if (sseSampleCountRef.current % 5 === 0) {
            void apiClient
              .getMotor(deviceId)
              .then((updatedDetail) => {
                setMotor(updatedDetail);
              })
              .catch(() => {
                // Keep latest streamed telemetry if background score refresh fails.
              });
          }
        },
        onEvent: (payload: SseEventPayload) => {
          setOpenEvents((prev) => mergeLiveEvent(prev, payload));
          void apiClient
            .getMotor(deviceId)
            .then((updatedDetail) => {
              setMotor(updatedDetail);
            })
            .catch(() => {
              // Keep latest event state if background score refresh fails.
            });
        },
      },
    );

    return () => {
      controller.close();
    };
  }, [
    loadState,
    deviceId,
    apiClient,
    getAccessToken,
    refreshAccessToken,
    streamReconnectTick,
  ]);

  const handleAcknowledge = async (eventId: number) => {
    setBusyEventId(eventId);
    setActionError(null);
    try {
      const updated = await apiClient.acknowledgeEvent(eventId);
      setOpenEvents((prev) =>
        prev.map((ev) => (ev.id === eventId ? updated : ev)),
      );
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to acknowledge event.",
      );
    } finally {
      setBusyEventId(null);
    }
  };

  const handleRecordReset = async (eventId: number) => {
    setBusyEventId(eventId);
    setActionError(null);
    try {
      const updated = await apiClient.recordEventReset(eventId);
      setOpenEvents((prev) =>
        prev.map((ev) => (ev.id === eventId ? updated : ev)),
      );
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to record fault-clear confirmation.",
      );
    } finally {
      setBusyEventId(null);
    }
  };

  const measurements: TelemetryMeasurements = useMemo(
    () => motor?.latest_telemetry?.measurements ?? {},
    [motor],
  );

  const isThreePhase = useMemo(() => {
    if (motor?.motor_profile.motor_type === "three_phase") {
      return true;
    }
    return Boolean(
      measurements.voltage_v_l1 ||
        measurements.voltage_v_l2 ||
        measurements.voltage_v_l3 ||
        measurements.current_a_l1 ||
        measurements.current_a_l2 ||
        measurements.current_a_l3,
    );
  }, [motor, measurements]);

  const chartOptions = useMemo<ChartMetricOption[]>(() => {
    if (isThreePhase) {
      return [
        { key: "temperature_c", label: "Temperature", unitFallback: "C" },
        { key: "rpm", label: "Speed", unitFallback: "rpm" },
        { key: "voltage_v_l1", label: "Voltage L1", unitFallback: "V" },
        { key: "current_a_l1", label: "Current L1", unitFallback: "A" },
        { key: "frequency_hz", label: "Frequency", unitFallback: "Hz" },
        { key: "vibration_rms_g", label: "Vibration RMS", unitFallback: "g" },
      ];
    }
    return [
      { key: "temperature_c", label: "Temperature", unitFallback: "C" },
      { key: "rpm", label: "Speed", unitFallback: "rpm" },
      { key: "voltage_v", label: "Voltage", unitFallback: "V" },
      { key: "current_a", label: "Current", unitFallback: "A" },
      { key: "frequency_hz", label: "Frequency", unitFallback: "Hz" },
      { key: "vibration_rms_g", label: "Vibration RMS", unitFallback: "g" },
    ];
  }, [isThreePhase]);

  const activeChartOption =
    chartOptions.find((opt) => opt.key === selectedChartKey) ??
    chartOptions[0] ?? {
      key: "temperature_c" as MeasurementKey,
      label: "Temperature",
      unitFallback: "C",
    };

  const chartData = useMemo(
    () =>
      history.map((point) => {
        const reading = point.measurements[activeChartOption.key];
        return {
          time: formatShortTime(point.ts),
          value:
            reading && reading.value !== null && Number.isFinite(reading.value)
              ? reading.value
              : null,
        };
      }),
    [history, activeChartOption.key],
  );

  const hasChartNumericData = chartData.some((d) => d.value !== null);

  const sensorStatuses = useMemo(
    () => extractSensorStatuses(measurements),
    [measurements],
  );
  const faultedSensors = sensorStatuses.filter((s) => s.status !== "ok");

  const motorAlarmEvents = openEvents.filter(
    (ev) => ev.category !== "sensor_fault",
  );
  const sensorFaultEvents = openEvents.filter(
    (ev) => ev.category === "sensor_fault",
  );

  const userCanAcknowledge = user ? canAcknowledgeEvents(user.role) : false;
  const userCanRecordReset = user ? canRecordFaultReset(user.role) : false;

  const getThresholdBounds = (
    key: MeasurementKey,
  ): { warnMax: number | null; criticalMax: number | null } => {
    const raw = motor?.motor_profile.thresholds[key];
    if (typeof raw !== "object" || raw === null) {
      return { warnMax: null, criticalMax: null };
    }
    const entry = raw as Record<string, unknown>;
    return {
      warnMax: typeof entry.warn_max === "number" ? entry.warn_max : null,
      criticalMax:
        typeof entry.critical_max === "number" ? entry.critical_max : null,
    };
  };

  if (loadState === "loading") {
    return (
      <section className="page-section" aria-label="Live motor monitoring">
        <StateNotice
          variant="loading"
          title={`Loading ${deviceId || "motor"}`}
          message="Fetching motor profile, latest telemetry, and open events..."
        />
      </section>
    );
  }

  if (loadState === "error" || !motor) {
    return (
      <section className="page-section" aria-label="Live motor monitoring">
        <StateNotice
          variant="error"
          title="Unable to load motor monitor"
          message={errorMessage ?? "Motor record could not be retrieved."}
          onRetry={() => {
            void loadInitialData();
          }}
          action={
            <Link to="/motors" className="btn btn-ghost">
              Back to motors
            </Link>
          }
        />
      </section>
    );
  }

  const tempBounds = getThresholdBounds("temperature_c");
  const rpmBounds = getThresholdBounds("rpm");
  const freqBounds = getThresholdBounds("frequency_hz");
  const vibBounds = getThresholdBounds("vibration_rms_g");
  const voltBounds = getThresholdBounds("voltage_v");
  const currBounds = getThresholdBounds("current_a");

  return (
    <section className="page-section" aria-labelledby="motor-live-heading">
      <div className="page-header">
        <div>
          <div className="breadcrumb">
            <Link to="/motors">Motors Overview</Link>
            <span aria-hidden="true">/</span>
            <span>{motor.device_id}</span>
          </div>
          <h1 id="motor-live-heading">{motor.name}</h1>
          <p className="page-subtitle">
            {motor.plant} / {motor.line} / {motor.machine} · Profile{" "}
            {motor.motor_profile_id} ({motor.motor_profile.motor_type})
          </p>
        </div>

        <div className="live-status-controls">
          <span
            className={`sse-pill sse-pill--${streamState}`}
            role="status"
            aria-live="polite"
            data-testid="sse-status"
          >
            {getStreamStatusLabel(streamState, streamAttempt)}
          </span>
          {streamState !== "connected" ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setStreamReconnectTick((n) => n + 1);
              }}
            >
              Reconnect stream
            </button>
          ) : null}
        </div>
      </div>

      {streamError && streamState !== "connected" ? (
        <div className="alert alert-warning" role="status">
          Live stream notice: {streamError}
        </div>
      ) : null}

      <div className="motor-meta-strip">
        <div className="meta-item">
          <span className="meta-label">Connection</span>
          {motor.status === "offline" ? (
            <span
              className="status-badge status-badge--offline"
              data-testid="live-offline-indicator"
            >
              Offline
            </span>
          ) : motor.status === "online" ? (
            <span className="status-badge status-badge--online">Online</span>
          ) : (
            <span className="status-badge status-badge--unknown">
              Status unknown
            </span>
          )}
        </div>

        <div className="meta-item">
          <span className="meta-label">Operating state</span>
          <span className="motor-state-pill">
            {motor.latest_telemetry?.state ?? "unknown"}
          </span>
        </div>

        <div className="meta-item">
          <span className="meta-label">Motor alarm state</span>
          <span className={`alarm-badge alarm-badge--${motor.alarm_state}`}>
            {motor.alarm_state}
          </span>
        </div>

        <div className="meta-item">
          <span className="meta-label">Last sample</span>
          <span>
            {formatTimestamp(
              motor.latest_telemetry?.ts ?? motor.last_seen_at,
            )}
          </span>
        </div>
      </div>

      {(() => {
        const hs = motor.health_score;
        const minConf = hs?.min_confidence ?? DEFAULT_MIN_HEALTH_CONFIDENCE;
        const hasSufficientConfidence =
          hs !== undefined && hs !== null && hs.confidence >= minConf;
        const scoreTone = !hasSufficientConfidence
          ? "nodata"
          : hs.score >= 80
            ? "good"
            : hs.score >= 50
              ? "warn"
              : "critical";

        return (
          <section
            className={`panel health-score-card health-score-card--${scoreTone}`}
            aria-labelledby="health-score-heading"
            data-testid="health-score-card"
          >
            <div className="health-score-header">
              <div>
                <h2 id="health-score-heading">Motor Health Score</h2>
                <p className="panel-subtitle">
                  {hs?.label ?? "decision-support indicator"} — not a diagnosis
                </p>
              </div>
              <div className="health-score-readout">
                {hasSufficientConfidence ? (
                  <span
                    className="health-score-number"
                    data-testid="health-score-value"
                  >
                    {hs.score.toFixed(1)}
                    <span className="health-score-denom"> / 100</span>
                  </span>
                ) : (
                  <span
                    className="metric-value--nodata"
                    data-testid="health-score-value"
                  >
                    insufficient data
                  </span>
                )}
                {hs ? (
                  <span
                    className="health-confidence-pill"
                    data-testid="health-score-confidence"
                  >
                    Confidence: {(hs.confidence * 100).toFixed(0)}% (min{" "}
                    {(minConf * 100).toFixed(0)}%)
                  </span>
                ) : null}
              </div>
            </div>

            {hs &&
            (hs.contributing_factors.length > 0 ||
              hs.missing_inputs.length > 0) ? (
              <div className="health-score-details">
                {hs.contributing_factors.length > 0 ? (
                  <div>
                    <span className="meta-label">Contributing factors</span>
                    <ul className="health-factor-list">
                      {hs.contributing_factors.map((factor) => (
                        <li key={factor}>{factor}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
                {hs.missing_inputs.length > 0 ? (
                  <div>
                    <span className="meta-label">Missing inputs</span>
                    <ul className="health-factor-list">
                      {hs.missing_inputs.map((missingItem) => (
                        <li key={missingItem}>{missingItem}</li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            ) : null}
          </section>
        );
      })()}

      {motor.latest_telemetry === null ? (
        <StateNotice
          variant="empty"
          title="No telemetry samples received yet"
          message="Waiting for incoming telemetry from this motor. All channels display 'no data' until a valid sample arrives."
        />
      ) : null}

      <div className="metrics-grid" aria-label="Live telemetry measurements">
        <MetricTile
          title="Temperature"
          measurementKey="temperature_c"
          reading={measurements.temperature_c}
          warnMax={tempBounds.warnMax}
          criticalMax={tempBounds.criticalMax}
        />

        <MetricTile
          title="RPM"
          measurementKey="rpm"
          reading={measurements.rpm}
          warnMax={rpmBounds.warnMax}
          criticalMax={rpmBounds.criticalMax}
        />

        {isThreePhase ? (
          <MultiPhaseTile
            title="Voltage"
            fallbackUnit="V"
            phases={[
              {
                label: "L1",
                key: "voltage_v_l1",
                reading: measurements.voltage_v_l1,
              },
              {
                label: "L2",
                key: "voltage_v_l2",
                reading: measurements.voltage_v_l2,
              },
              {
                label: "L3",
                key: "voltage_v_l3",
                reading: measurements.voltage_v_l3,
              },
            ]}
          />
        ) : (
          <MetricTile
            title="Voltage"
            measurementKey="voltage_v"
            reading={measurements.voltage_v}
            warnMax={voltBounds.warnMax}
            criticalMax={voltBounds.criticalMax}
          />
        )}

        {isThreePhase ? (
          <MultiPhaseTile
            title="Current"
            fallbackUnit="A"
            phases={[
              {
                label: "L1",
                key: "current_a_l1",
                reading: measurements.current_a_l1,
              },
              {
                label: "L2",
                key: "current_a_l2",
                reading: measurements.current_a_l2,
              },
              {
                label: "L3",
                key: "current_a_l3",
                reading: measurements.current_a_l3,
              },
            ]}
          />
        ) : (
          <MetricTile
            title="Current"
            measurementKey="current_a"
            reading={measurements.current_a}
            warnMax={currBounds.warnMax}
            criticalMax={currBounds.criticalMax}
          />
        )}

        <MetricTile
          title="Frequency"
          measurementKey="frequency_hz"
          reading={measurements.frequency_hz}
          warnMax={freqBounds.warnMax}
          criticalMax={freqBounds.criticalMax}
        />

        <div
          className={`metric-tile ${
            measurements.vibration_rms_g?.status === "fault" ||
            measurements.vibration_rms_g?.status === "missing"
              ? "metric-tile--fault"
              : ""
          }`}
          data-testid="metric-tile-vibration"
        >
          <div className="metric-tile-header">
            <span className="metric-title">Vibration</span>
            {measurements.vibration_rms_g?.status === "fault" ? (
              <span className="sensor-mini-tag">Sensor fault</span>
            ) : null}
          </div>
          {(() => {
            const rms = formatReadingWithUnit(
              measurements.vibration_rms_g,
              "vibration_rms_g",
            );
            const peak = formatReadingWithUnit(
              measurements.vibration_peak_g,
              "vibration_peak_g",
            );
            const crest = formatMeasurementValue(
              measurements.vibration_crest_factor,
              "vibration_crest_factor",
            );
            const kurt = formatMeasurementValue(
              measurements.vibration_kurtosis,
              "vibration_kurtosis",
            );
            return (
              <>
                <div className="metric-reading">
                  <span
                    className={`metric-value ${rms.isNull ? "metric-value--nodata" : ""}`}
                    data-testid="metric-value-vibration_rms_g"
                  >
                    {rms.valueText}
                  </span>
                  {rms.unitText ? (
                    <span className="metric-unit">{rms.unitText}</span>
                  ) : null}
                </div>
                <div className="vibration-substats">
                  <span>
                    Peak:{" "}
                    <strong>
                      {peak.valueText}
                      {!peak.isNull && peak.unitText ? ` ${peak.unitText}` : ""}
                    </strong>
                  </span>
                  <span>
                    CF: <strong>{crest}</strong> · Kurt: <strong>{kurt}</strong>
                  </span>
                </div>
                {vibBounds.warnMax !== null && !rms.isNull ? (
                  <div className="metric-gauge-placeholder">
                    RMS advisory warn: {vibBounds.warnMax}{" "}
                    {rms.unitText || "g"}
                  </div>
                ) : null}
              </>
            );
          })()}
        </div>
      </div>

      <section className="panel chart-panel" aria-labelledby="live-trend-heading">
        <div className="panel-header">
          <div>
            <h2 id="live-trend-heading">Live Telemetry Trend</h2>
            <p className="panel-subtitle">
              Recent samples + live SSE updates ({activeChartOption.label})
            </p>
          </div>
          <div className="chart-selector" role="group" aria-label="Chart metric">
            {chartOptions.map((opt) => (
              <button
                key={opt.key}
                type="button"
                className={`btn btn-chip ${
                  activeChartOption.key === opt.key ? "btn-chip--active" : ""
                }`}
                aria-pressed={activeChartOption.key === opt.key}
                onClick={() => {
                  setSelectedChartKey(opt.key);
                }}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {hasChartNumericData ? (
          <div className="chart-wrapper">
            <ResponsiveContainer width="100%" height={240}>
              <LineChart
                data={chartData}
                margin={{ top: 10, right: 16, bottom: 4, left: 0 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis
                  dataKey="time"
                  tick={{ fontSize: 12, fill: "#475569" }}
                  minTickGap={24}
                />
                <YAxis
                  tick={{ fontSize: 12, fill: "#475569" }}
                  width={54}
                  domain={["auto", "auto"]}
                />
                <Tooltip />
                <Line
                  type="monotone"
                  dataKey="value"
                  name={`${activeChartOption.label} (${activeChartOption.unitFallback})`}
                  stroke="#1d4ed8"
                  strokeWidth={2}
                  dot={false}
                  connectNulls={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <StateNotice
            variant="empty"
            title="No numeric trend points"
            message="No valid numeric samples are available for this channel yet."
          />
        )}
      </section>

      {actionError ? (
        <div className="alert alert-error" role="alert">
          <strong>Action error:</strong> {actionError}
        </div>
      ) : null}

      <div className="diagnostics-split">
        <section
          className="panel panel--motor-alarms"
          aria-labelledby="motor-alarms-heading"
          data-testid="motor-alarms-panel"
        >
          <div className="panel-header">
            <div>
              <h2 id="motor-alarms-heading">Motor Alarms</h2>
              <p className="panel-subtitle">
                Motor electrical, thermal, and mechanical fault conditions.
              </p>
            </div>
            <span className={`alarm-badge alarm-badge--${motor.alarm_state}`}>
              {motor.alarm_state}
            </span>
          </div>

          {motorAlarmEvents.length === 0 ? (
            <StateNotice
              variant="empty"
              title="No active motor alarms"
              message="No open motor fault or system alarm events are active for this motor."
            />
          ) : (
            <ul className="event-list">
              {motorAlarmEvents.map((ev) => (
                <li
                  key={ev.id}
                  className={`event-item event-item--${ev.severity}`}
                >
                  <div className="event-item-top">
                    <span className={`alarm-badge alarm-badge--${ev.severity}`}>
                      {ev.severity}
                    </span>
                    <code className="event-code">{ev.code}</code>
                    <span className="event-time">{formatTimestamp(ev.ts)}</span>
                  </div>
                  <p className="event-message">{ev.message}</p>
                  <div className="event-actions">
                    {ev.acknowledged_at ? (
                      <span className="event-done-note">
                        Acknowledged {formatTimestamp(ev.acknowledged_at)}
                      </span>
                    ) : userCanAcknowledge ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={busyEventId === ev.id}
                        onClick={() => {
                          void handleAcknowledge(ev.id);
                        }}
                      >
                        Acknowledge
                      </button>
                    ) : null}

                    {ev.reset_at ? (
                      <span className="event-done-note">
                        Cleared recorded {formatTimestamp(ev.reset_at)}
                      </span>
                    ) : userCanRecordReset ? (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={busyEventId === ev.id}
                        onClick={() => {
                          void handleRecordReset(ev.id);
                        }}
                      >
                        Record fault cleared
                      </button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section
          className="panel panel--sensor-status"
          aria-labelledby="sensor-status-heading"
          data-testid="sensor-status-panel"
        >
          <div className="panel-header">
            <div>
              <h2 id="sensor-status-heading">Sensor status</h2>
              <p className="panel-subtitle">
                Instrumentation &amp; telemetry channel health (separate from
                motor alarms).
              </p>
            </div>
            <span
              className={`sensor-summary-badge ${
                faultedSensors.length > 0 || sensorFaultEvents.length > 0
                  ? "sensor-summary-badge--fault"
                  : "sensor-summary-badge--ok"
              }`}
            >
              {faultedSensors.length > 0 || sensorFaultEvents.length > 0
                ? `${String(
                    Math.max(faultedSensors.length, sensorFaultEvents.length),
                  )} sensor issue(s)`
                : "Sensors OK"}
            </span>
          </div>

          {sensorFaultEvents.length > 0 ? (
            <ul className="event-list sensor-fault-events">
              {sensorFaultEvents.map((ev) => (
                <li
                  key={ev.id}
                  className="event-item event-item--sensor-fault"
                >
                  <div className="event-item-top">
                    <span className="sensor-fault-pill">Sensor fault</span>
                    <code className="event-code">{ev.code}</code>
                    <span className="event-time">{formatTimestamp(ev.ts)}</span>
                  </div>
                  <p className="event-message">{ev.message}</p>
                  <div className="event-actions">
                    {ev.acknowledged_at ? (
                      <span className="event-done-note">
                        Acknowledged {formatTimestamp(ev.acknowledged_at)}
                      </span>
                    ) : userCanAcknowledge ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        disabled={busyEventId === ev.id}
                        onClick={() => {
                          void handleAcknowledge(ev.id);
                        }}
                      >
                        Acknowledge
                      </button>
                    ) : null}

                    {ev.reset_at ? (
                      <span className="event-done-note">
                        Cleared recorded {formatTimestamp(ev.reset_at)}
                      </span>
                    ) : userCanRecordReset ? (
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={busyEventId === ev.id}
                        onClick={() => {
                          void handleRecordReset(ev.id);
                        }}
                      >
                        Record fault cleared
                      </button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          ) : null}

          {sensorStatuses.length === 0 ? (
            <StateNotice
              variant="empty"
              title="No sensor diagnostics available"
              message="Sensor status will populate once telemetry channels are received."
            />
          ) : (
            <ul className="sensor-channel-list">
              {sensorStatuses.map((channel) => (
                <li
                  key={channel.key}
                  className={`sensor-channel-row sensor-channel-row--${channel.status}`}
                >
                  <div className="sensor-channel-info">
                    <span className="sensor-channel-name">{channel.label}</span>
                    <code className="sensor-channel-key">{channel.key}</code>
                  </div>
                  <div className="sensor-channel-state">
                    <span className="sensor-channel-val">
                      {channel.valueText}
                      {channel.valueText !== "no data" && channel.unit
                        ? ` ${channel.unit}`
                        : ""}
                    </span>
                    <span
                      className={`sensor-status-tag sensor-status-tag--${channel.status}`}
                    >
                      {channel.status}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </section>
  );
}
