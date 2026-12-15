import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { StateNotice } from "../components/StateNotice";
import type { MotorListItemResponse } from "../types/api";
import { formatTimestamp } from "../utils/formatters";

type LoadState = "loading" | "ready" | "error";

function formatAlarmLabel(alarmState: string): string {
  switch (alarmState) {
    case "critical":
      return "Critical";
    case "warning":
      return "Warning";
    default:
      return "Normal";
  }
}

function formatMotorStateLabel(state: string | undefined): string {
  if (!state) {
    return "unknown";
  }
  return state;
}

export function MotorsOverviewPage() {
  const { apiClient } = useAuth();
  const [motors, setMotors] = useState<MotorListItemResponse[]>([]);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const loadMotors = useCallback(
    async (isBackgroundRefresh = false, signal?: AbortSignal) => {
      if (isBackgroundRefresh) {
        setRefreshing(true);
      } else {
        setLoadState("loading");
      }
      setErrorMessage(null);
      try {
        const items = await apiClient.listMotors(undefined, signal);
        if (signal?.aborted) {
          return;
        }
        setMotors(items);
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        const message =
          err instanceof ApiClientError
            ? err.message
            : "Failed to load monitored motors.";
        setErrorMessage(message);
        setLoadState("error");
      } finally {
        if (!signal?.aborted) {
          setRefreshing(false);
        }
      }
    },
    [apiClient],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadMotors(false, controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadMotors]);

  const offlineCount = motors.filter((m) => m.status === "offline").length;
  const alertCount = motors.filter(
    (m) => m.alarm_state === "warning" || m.alarm_state === "critical",
  ).length;

  return (
    <section className="page-section" aria-labelledby="motors-overview-heading">
      <div className="page-header">
        <div>
          <h1 id="motors-overview-heading">Motors Overview</h1>
          <p className="page-subtitle">
            Fleet health summary across permitted induction motor assets.
          </p>
        </div>

        <div className="page-actions">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              void loadMotors(true);
            }}
            disabled={loadState === "loading" || refreshing}
          >
            {refreshing ? "Refreshing..." : "Refresh"}
          </button>
        </div>
      </div>

      {loadState === "ready" && motors.length > 0 ? (
        <div className="summary-strip" aria-label="Fleet counts">
          <div className="summary-chip">
            <span className="summary-label">Total motors</span>
            <strong className="summary-value">{motors.length}</strong>
          </div>
          <div className="summary-chip">
            <span className="summary-label">Offline</span>
            <strong
              className={`summary-value ${offlineCount > 0 ? "text-danger" : ""}`}
            >
              {offlineCount}
            </strong>
          </div>
          <div className="summary-chip">
            <span className="summary-label">Active alarms</span>
            <strong
              className={`summary-value ${alertCount > 0 ? "text-warning" : ""}`}
            >
              {alertCount}
            </strong>
          </div>
        </div>
      ) : null}

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading motors"
          message="Fetching registered motors and latest telemetry snapshots..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load motors"
          message={errorMessage ?? "An unexpected error occurred."}
          onRetry={() => {
            void loadMotors(false);
          }}
        />
      ) : null}

      {loadState === "ready" && motors.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No motors available"
          message="No motors are registered or permitted for your account yet."
          onRetry={() => {
            void loadMotors(false);
          }}
          retryLabel="Check again"
        />
      ) : null}

      {loadState === "ready" && motors.length > 0 ? (
        <div className="motors-grid">
          {motors.map((motor) => {
            const isOffline = motor.status === "offline";
            const motorState = formatMotorStateLabel(
              motor.latest_telemetry?.state,
            );
            const alarmLabel = formatAlarmLabel(motor.alarm_state);

            return (
              <article
                key={motor.device_id}
                className={`motor-card ${isOffline ? "motor-card--offline" : ""}`}
                data-testid={`motor-card-${motor.device_id}`}
              >
                <div className="motor-card-top">
                  <div>
                    <h2 className="motor-card-title">{motor.name}</h2>
                    <p className="motor-card-meta">
                      <span>{motor.device_id}</span>
                      <span aria-hidden="true">·</span>
                      <span>
                        {motor.plant} / {motor.line} / {motor.machine}
                      </span>
                    </p>
                  </div>

                  {isOffline ? (
                    <span
                      className="status-badge status-badge--offline"
                      data-testid={`offline-indicator-${motor.device_id}`}
                    >
                      Offline
                    </span>
                  ) : motor.status === "online" ? (
                    <span className="status-badge status-badge--online">
                      Online
                    </span>
                  ) : (
                    <span className="status-badge status-badge--unknown">
                      Status unknown
                    </span>
                  )}
                </div>

                <dl className="motor-card-details">
                  <div className="detail-row">
                    <dt>State</dt>
                    <dd>
                      <span className={`motor-state-pill motor-state--${motorState}`}>
                        {motorState}
                      </span>
                    </dd>
                  </div>

                  <div className="detail-row">
                    <dt>Alarm state</dt>
                    <dd>
                      <span
                        className={`alarm-badge alarm-badge--${motor.alarm_state}`}
                      >
                        {alarmLabel}
                      </span>
                    </dd>
                  </div>

                  <div className="detail-row">
                    <dt>Last seen</dt>
                    <dd>{formatTimestamp(motor.last_seen_at)}</dd>
                  </div>

                  <div className="detail-row">
                    <dt>Open events</dt>
                    <dd>{motor.open_events_count}</dd>
                  </div>
                </dl>

                <div className="motor-card-footer">
                  <span className="profile-chip">{motor.motor_profile_id}</span>
                  <Link
                    to={`/motors/${encodeURIComponent(motor.device_id)}`}
                    className="btn btn-primary"
                  >
                    Live monitor
                  </Link>
                </div>
              </article>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
