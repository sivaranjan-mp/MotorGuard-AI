import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import {
  canAcknowledgeEvents,
  canRecordFaultReset,
} from "../auth/permissions";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { StateNotice } from "../components/StateNotice";
import type {
  EventCategory,
  EventResponse,
  EventSeverity,
  MotorListItemResponse,
} from "../types/api";
import { formatTimestamp } from "../utils/formatters";

type LoadState = "loading" | "ready" | "error";
type OpenClosedFilter = "all" | "open" | "closed";

const PAGE_LIMIT = 50;

export function EventsPage() {
  const { apiClient, user } = useAuth();

  const [motors, setMotors] = useState<MotorListItemResponse[]>([]);
  const [events, setEvents] = useState<EventResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  const [deviceFilter, setDeviceFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<"" | EventCategory>("");
  const [severityFilter, setSeverityFilter] = useState<"" | EventSeverity>("");
  const [statusFilter, setStatusFilter] = useState<OpenClosedFilter>("all");
  const [offset, setOffset] = useState(0);

  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyEventId, setBusyEventId] = useState<number | null>(null);
  const [resetTarget, setResetTarget] = useState<EventResponse | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void apiClient
      .listMotors(undefined, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) {
          setMotors(items);
        }
      })
      .catch(() => {
        // Motor dropdown is supplementary; event loading handles errors directly.
      });
    return () => {
      controller.abort();
    };
  }, [apiClient]);

  const loadEvents = useCallback(
    async (signal?: AbortSignal) => {
      setLoadState("loading");
      setErrorMessage(null);
      try {
        const page = await apiClient.listEvents(
          {
            device_id: deviceFilter || null,
            category: categoryFilter || null,
            severity: severityFilter || null,
            open_only: statusFilter === "open",
            limit: PAGE_LIMIT,
            offset,
          },
          signal,
        );
        if (signal?.aborted) {
          return;
        }
        setEvents(page.items);
        setTotal(page.total);
        setHasMore(page.has_more);
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load advisory events.",
        );
        setLoadState("error");
      }
    },
    [
      apiClient,
      deviceFilter,
      categoryFilter,
      severityFilter,
      statusFilter,
      offset,
    ],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadEvents(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadEvents]);

  const displayedEvents =
    statusFilter === "closed"
      ? events.filter((ev) => ev.cleared_at !== null)
      : events;

  const userCanAck = user ? canAcknowledgeEvents(user.role) : false;
  const userCanReset = user ? canRecordFaultReset(user.role) : false;

  const handleAcknowledge = async (eventId: number) => {
    setBusyEventId(eventId);
    setActionError(null);
    try {
      const updated = await apiClient.acknowledgeEvent(eventId);
      setEvents((prev) => prev.map((ev) => (ev.id === eventId ? updated : ev)));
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

  const handleConfirmReset = async (note: string | null) => {
    if (!resetTarget) {
      return;
    }
    const targetId = resetTarget.id;
    setBusyEventId(targetId);
    setActionError(null);
    try {
      const updated = await apiClient.recordEventReset(
        targetId,
        note !== null ? { note } : undefined,
      );
      setEvents((prev) =>
        prev.map((ev) => (ev.id === targetId ? updated : ev)),
      );
      setResetTarget(null);
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to record reset confirmation.",
      );
    } finally {
      setBusyEventId(null);
    }
  };

  return (
    <section className="page-section" aria-labelledby="events-page-heading">
      <div className="page-header">
        <div>
          <h1 id="events-page-heading">Advisory Events</h1>
          <p className="page-subtitle">
            Motor faults, sensor faults, and system alerts across permitted
            devices.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => {
            void loadEvents();
          }}
          disabled={loadState === "loading"}
        >
          Refresh
        </button>
      </div>

      <form
        className="filter-bar"
        aria-label="Filter advisory events"
        onSubmit={(e) => {
          e.preventDefault();
        }}
      >
        <div className="form-field">
          <label htmlFor="filter-device">Device</label>
          <select
            id="filter-device"
            value={deviceFilter}
            onChange={(e) => {
              setDeviceFilter(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All devices</option>
            {motors.map((m) => (
              <option key={m.device_id} value={m.device_id}>
                {m.device_id} — {m.name}
              </option>
            ))}
          </select>
        </div>

        <div className="form-field">
          <label htmlFor="filter-category">Category</label>
          <select
            id="filter-category"
            value={categoryFilter}
            onChange={(e) => {
              setCategoryFilter(e.target.value as "" | EventCategory);
              setOffset(0);
            }}
          >
            <option value="">All categories</option>
            <option value="motor_fault">Motor fault</option>
            <option value="sensor_fault">Sensor fault</option>
            <option value="system">System</option>
          </select>
        </div>

        <div className="form-field">
          <label htmlFor="filter-severity">Severity</label>
          <select
            id="filter-severity"
            value={severityFilter}
            onChange={(e) => {
              setSeverityFilter(e.target.value as "" | EventSeverity);
              setOffset(0);
            }}
          >
            <option value="">All severities</option>
            <option value="info">Info</option>
            <option value="warning">Warning</option>
            <option value="critical">Critical</option>
          </select>
        </div>

        <div className="form-field">
          <label htmlFor="filter-status">Status</label>
          <select
            id="filter-status"
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value as OpenClosedFilter);
              setOffset(0);
            }}
          >
            <option value="all">Open &amp; closed</option>
            <option value="open">Open only</option>
            <option value="closed">Closed only</option>
          </select>
        </div>

        <div className="filter-actions">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => {
              setDeviceFilter("");
              setCategoryFilter("");
              setSeverityFilter("");
              setStatusFilter("all");
              setOffset(0);
            }}
          >
            Clear filters
          </button>
        </div>
      </form>

      {actionError ? (
        <div className="alert alert-error" role="alert">
          <strong>Action error:</strong> {actionError}
        </div>
      ) : null}

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading events"
          message="Fetching filtered advisory events..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load events"
          message={errorMessage ?? "Failed to fetch advisory events."}
          onRetry={() => {
            void loadEvents();
          }}
        />
      ) : null}

      {loadState === "ready" && displayedEvents.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No matching events"
          message="No advisory events match the selected filters."
        />
      ) : null}

      {loadState === "ready" && displayedEvents.length > 0 ? (
        <div className="panel">
          <div className="table-scroll">
            <table className="data-table" aria-label="Advisory events table">
              <thead>
                <tr>
                  <th scope="col">Timestamp</th>
                  <th scope="col">Device</th>
                  <th scope="col">Category</th>
                  <th scope="col">Severity</th>
                  <th scope="col">Code &amp; Message</th>
                  <th scope="col">Status</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {displayedEvents.map((ev) => {
                  const isSensor = ev.category === "sensor_fault";
                  return (
                    <tr key={ev.id} data-testid={`event-row-${String(ev.id)}`}>
                      <td className="nowrap">{formatTimestamp(ev.ts)}</td>
                      <td className="nowrap">
                        <Link
                          to={`/motors/${encodeURIComponent(ev.device_id)}`}
                          className="table-link"
                        >
                          {ev.device_id}
                        </Link>
                      </td>
                      <td className="nowrap">
                        <span
                          className={
                            isSensor
                              ? "sensor-fault-pill"
                              : "motor-state-pill"
                          }
                        >
                          {ev.category.replace("_", " ")}
                        </span>
                      </td>
                      <td className="nowrap">
                        <span
                          className={`alarm-badge alarm-badge--${ev.severity}`}
                        >
                          {ev.severity}
                        </span>
                      </td>
                      <td>
                        <div className="event-cell-msg">
                          <code className="event-code">{ev.code}</code>
                          <span>{ev.message}</span>
                        </div>
                      </td>
                      <td className="nowrap">
                        <div className="status-stack">
                          <span
                            className={`status-badge ${
                              ev.cleared_at
                                ? "status-badge--online"
                                : "status-badge--unknown"
                            }`}
                          >
                            {ev.cleared_at ? "Closed" : "Open"}
                          </span>
                          {ev.acknowledged_at ? (
                            <span className="event-done-note">
                              Acked {formatTimestamp(ev.acknowledged_at)}
                            </span>
                          ) : null}
                          {ev.reset_at ? (
                            <span className="event-done-note">
                              Reset recorded {formatTimestamp(ev.reset_at)}
                            </span>
                          ) : null}
                        </div>
                      </td>
                      <td className="nowrap">
                        <div className="table-actions">
                          {ev.acknowledged_at === null && userCanAck ? (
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

                          {ev.reset_at === null && userCanReset ? (
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={busyEventId === ev.id}
                              onClick={() => {
                                setResetTarget(ev);
                              }}
                            >
                              Record reset
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="pagination-bar">
            <span className="pagination-info">
              Showing {displayedEvents.length} of {total} total record(s)
            </span>
            <div className="pagination-buttons">
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={offset === 0}
                onClick={() => {
                  setOffset((prev) => Math.max(0, prev - PAGE_LIMIT));
                }}
              >
                Previous
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!hasMore}
                onClick={() => {
                  setOffset((prev) => prev + PAGE_LIMIT);
                }}
              >
                Next
              </button>
            </div>
          </div>
        </div>
      ) : null}

      <ConfirmDialog
        open={resetTarget !== null}
        title={
          resetTarget
            ? `Record fault reset confirmation (${resetTarget.code})`
            : "Record fault reset confirmation"
        }
        description={
          resetTarget
            ? `Confirm that an authorized engineer or administrator verified field clearance for ${resetTarget.device_id} (${resetTarget.code}).`
            : ""
        }
        safetyNotice="This action records a human confirmation in the advisory audit log only. It does NOT control the motor, switch contactors/relays, or restart any hardware."
        confirmLabel="Confirm reset record"
        busy={resetTarget !== null && busyEventId === resetTarget.id}
        showNoteInput
        noteLabel="Field verification note (optional)"
        onConfirm={(note) => {
          void handleConfirmReset(note);
        }}
        onCancel={() => {
          setResetTarget(null);
        }}
      />
    </section>
  );
}
