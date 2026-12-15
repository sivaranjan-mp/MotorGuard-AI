import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { ApiClientError } from "../api/client";
import { canEditMotorProfiles } from "../auth/permissions";
import { useAuth } from "../auth/useAuth";
import { StateNotice } from "../components/StateNotice";
import type { MotorProfileResponse, MotorType } from "../types/api";
import { MEASUREMENT_UNITS, type MeasurementKey } from "../types/telemetry";
import { MEASUREMENT_LABELS } from "../utils/formatters";
import {
  validateProfileDraft,
  type ProfileFormDraft,
  type ThresholdDraft,
} from "../utils/profileValidation";

type LoadState = "loading" | "ready" | "error";

function numberOrEmpty(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value)
    ? String(value)
    : "";
}

function profileToDraft(profile: MotorProfileResponse): ProfileFormDraft {
  const thresholds: Partial<Record<MeasurementKey, ThresholdDraft>> = {};
  const allKeys = Object.keys(MEASUREMENT_UNITS) as MeasurementKey[];

  for (const key of allKeys) {
    const raw = profile.thresholds[key];
    if (typeof raw === "object" && raw !== null) {
      const obj = raw as Record<string, unknown>;
      thresholds[key] = {
        unit: MEASUREMENT_UNITS[key],
        warn_min: numberOrEmpty(obj.warn_min),
        warn_max: numberOrEmpty(obj.warn_max),
        critical_min: numberOrEmpty(obj.critical_min),
        critical_max: numberOrEmpty(obj.critical_max),
        clear_min: numberOrEmpty(obj.clear_min),
        clear_max: numberOrEmpty(obj.clear_max),
        hysteresis: numberOrEmpty(obj.hysteresis),
        label: typeof obj.label === "string" ? obj.label : "",
      };
    }
  }

  const labelVal = profile.thresholds.label;
  return {
    motor_type:
      profile.motor_type === "three_phase" ? "three_phase" : "single_phase",
    rated_voltage_v: String(profile.rated_voltage_v),
    rated_current_a: String(profile.rated_current_a),
    rated_frequency_hz: String(profile.rated_frequency_hz),
    rated_speed_rpm: String(profile.rated_speed_rpm),
    pole_count: String(profile.pole_count),
    duty_class: profile.duty_class,
    thresholds_label: typeof labelVal === "string" ? labelVal : "",
    thresholds,
  };
}

export function ProfilesPage() {
  const { apiClient, user } = useAuth();
  const allowed = user ? canEditMotorProfiles(user.role) : false;

  const [profiles, setProfiles] = useState<MotorProfileResponse[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [draft, setDraft] = useState<ProfileFormDraft | null>(null);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saveFeedback, setSaveFeedback] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const loadProfiles = useCallback(
    async (signal?: AbortSignal) => {
      if (!allowed) {
        setLoadState("ready");
        return;
      }
      setLoadState("loading");
      setErrorMessage(null);
      try {
        const list = await apiClient.listProfiles(signal);
        if (signal?.aborted) {
          return;
        }
        setProfiles(list);
        if (list[0]) {
          const initial =
            list.find((p) => p.id === selectedId) ?? list[0];
          setSelectedId(initial.id);
          setDraft(profileToDraft(initial));
        }
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load motor profiles.",
        );
        setLoadState("error");
      }
    },
    [apiClient, allowed, selectedId],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadProfiles(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadProfiles]);

  const validation = useMemo(
    () => (draft ? validateProfileDraft(draft) : null),
    [draft],
  );

  if (!allowed) {
    return (
      <section className="page-section" aria-labelledby="profiles-heading">
        <h1 id="profiles-heading">Motor Profiles</h1>
        <StateNotice
          variant="error"
          title="Insufficient permissions"
          message="Engineer or administrator privileges are required to view and edit motor profile thresholds."
        />
      </section>
    );
  }

  const handleSelectProfile = (profileId: string) => {
    setSelectedId(profileId);
    setSaveFeedback(null);
    setSaveError(null);
    const found = profiles.find((p) => p.id === profileId);
    if (found) {
      setDraft(profileToDraft(found));
    }
  };

  const updateThresholdField = (
    key: MeasurementKey,
    field: keyof ThresholdDraft,
    value: string,
  ) => {
    setSaveFeedback(null);
    setSaveError(null);
    setDraft((prev) => {
      if (!prev) {
        return prev;
      }
      const existing = prev.thresholds[key];
      if (!existing) {
        return prev;
      }
      return {
        ...prev,
        thresholds: {
          ...prev.thresholds,
          [key]: {
            ...existing,
            [field]: value,
          },
        },
      };
    });
  };

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!draft || !selectedId || !validation) {
      return;
    }
    if (!validation.valid || !validation.parsedNameplate || !validation.parsedThresholds) {
      setSaveError("Fix validation errors before saving profile thresholds.");
      return;
    }

    setSaving(true);
    setSaveFeedback(null);
    setSaveError(null);
    try {
      const updated = await apiClient.updateProfile(selectedId, {
        motor_type: validation.parsedNameplate.motor_type,
        rated_voltage_v: validation.parsedNameplate.rated_voltage_v,
        rated_current_a: validation.parsedNameplate.rated_current_a,
        rated_frequency_hz: validation.parsedNameplate.rated_frequency_hz,
        rated_speed_rpm: validation.parsedNameplate.rated_speed_rpm,
        pole_count: validation.parsedNameplate.pole_count,
        duty_class: validation.parsedNameplate.duty_class,
        thresholds_label: validation.parsedNameplate.thresholds_label,
        thresholds: validation.parsedThresholds,
      });
      setProfiles((prev) =>
        prev.map((p) => (p.id === updated.id ? updated : p)),
      );
      setDraft(profileToDraft(updated));
      setSaveFeedback(`Saved profile ${updated.id} and updated audit log.`);
    } catch (err: unknown) {
      setSaveError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to save motor profile.",
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="page-section" aria-labelledby="profiles-heading">
      <div className="page-header">
        <div>
          <h1 id="profiles-heading">Motor Profiles &amp; Thresholds</h1>
          <p className="page-subtitle">
            Configure nameplate parameters and advisory threshold bounds (warn
            bounds strictly inside critical bounds).
          </p>
        </div>
      </div>

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading motor profiles"
          message="Fetching configured profiles and threshold definitions..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load profiles"
          message={errorMessage ?? "Profile query failed."}
          onRetry={() => {
            void loadProfiles();
          }}
        />
      ) : null}

      {loadState === "ready" && profiles.length === 0 ? (
        <StateNotice
          variant="empty"
          title="No motor profiles found"
          message="Seed demo profiles or configure profiles in the backend."
        />
      ) : null}

      {loadState === "ready" && draft ? (
        <form
          className="profile-editor"
          onSubmit={(e) => {
            void handleSubmit(e);
          }}
          noValidate
        >
          <div className="filter-bar">
            <div className="form-field">
              <label htmlFor="profile-select">Select profile</label>
              <select
                id="profile-select"
                value={selectedId}
                onChange={(e) => {
                  handleSelectProfile(e.target.value);
                }}
              >
                {profiles.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.id} ({p.motor_type})
                  </option>
                ))}
              </select>
            </div>
          </div>

          {saveFeedback ? (
            <div className="alert alert-success" role="status">
              {saveFeedback}
            </div>
          ) : null}

          {saveError ? (
            <div className="alert alert-error" role="alert">
              <strong>Save failed:</strong> {saveError}
            </div>
          ) : null}

          {validation && validation.formErrors.length > 0 ? (
            <div className="alert alert-error" role="alert">
              <strong>Validation errors:</strong>
              <ul className="inline-error-list">
                {validation.formErrors.map((msg) => (
                  <li key={msg}>{msg}</li>
                ))}
              </ul>
            </div>
          ) : null}

          <div className="panel">
            <h2>Nameplate Parameters</h2>
            <div className="nameplate-grid">
              <div className="form-field">
                <label htmlFor="pf-motor-type">Motor type</label>
                <select
                  id="pf-motor-type"
                  value={draft.motor_type}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev
                        ? { ...prev, motor_type: e.target.value as MotorType }
                        : prev,
                    );
                  }}
                >
                  <option value="single_phase">single_phase</option>
                  <option value="three_phase">three_phase</option>
                </select>
              </div>

              <div className="form-field">
                <label htmlFor="pf-voltage">Rated voltage (V)</label>
                <input
                  id="pf-voltage"
                  type="number"
                  step="any"
                  value={draft.rated_voltage_v}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev ? { ...prev, rated_voltage_v: e.target.value } : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-current">Rated current (A)</label>
                <input
                  id="pf-current"
                  type="number"
                  step="any"
                  value={draft.rated_current_a}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev ? { ...prev, rated_current_a: e.target.value } : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-frequency">Rated frequency (Hz)</label>
                <input
                  id="pf-frequency"
                  type="number"
                  step="any"
                  value={draft.rated_frequency_hz}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev
                        ? { ...prev, rated_frequency_hz: e.target.value }
                        : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-rpm">Rated speed (rpm)</label>
                <input
                  id="pf-rpm"
                  type="number"
                  step="any"
                  value={draft.rated_speed_rpm}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev ? { ...prev, rated_speed_rpm: e.target.value } : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-poles">Pole count (2-24)</label>
                <input
                  id="pf-poles"
                  type="number"
                  value={draft.pole_count}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev ? { ...prev, pole_count: e.target.value } : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-duty">Duty class</label>
                <input
                  id="pf-duty"
                  type="text"
                  value={draft.duty_class}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev ? { ...prev, duty_class: e.target.value } : prev,
                    );
                  }}
                />
              </div>

              <div className="form-field">
                <label htmlFor="pf-label">Thresholds label</label>
                <input
                  id="pf-label"
                  type="text"
                  value={draft.thresholds_label}
                  onChange={(e) => {
                    setDraft((prev) =>
                      prev
                        ? { ...prev, thresholds_label: e.target.value }
                        : prev,
                    );
                  }}
                />
              </div>
            </div>
          </div>

          <div className="panel">
            <h2>Channel Advisory Thresholds</h2>
            <div className="table-scroll">
              <table className="data-table" aria-label="Channel thresholds">
                <thead>
                  <tr>
                    <th scope="col">Channel</th>
                    <th scope="col">Unit</th>
                    <th scope="col">Crit Min</th>
                    <th scope="col">Warn Min</th>
                    <th scope="col">Warn Max</th>
                    <th scope="col">Crit Max</th>
                    <th scope="col">Hysteresis</th>
                  </tr>
                </thead>
                <tbody>
                  {(Object.keys(draft.thresholds) as MeasurementKey[]).map(
                    (key) => {
                      const row = draft.thresholds[key];
                      if (!row) {
                        return null;
                      }
                      const rowErrors = validation?.channelErrors[key] ?? [];
                      return (
                        <tr
                          key={key}
                          className={
                            rowErrors.length > 0 ? "threshold-row--invalid" : ""
                          }
                          data-testid={`threshold-row-${key}`}
                        >
                          <td>
                            <div className="threshold-channel-cell">
                              <strong>{MEASUREMENT_LABELS[key]}</strong>
                              <code>{key}</code>
                              {rowErrors.length > 0 ? (
                                <ul
                                  className="field-error-list"
                                  role="alert"
                                  data-testid={`threshold-errors-${key}`}
                                >
                                  {rowErrors.map((err) => (
                                    <li key={err}>{err}</li>
                                  ))}
                                </ul>
                              ) : null}
                            </div>
                          </td>
                          <td>{row.unit || "—"}</td>
                          <td>
                            <input
                              aria-label={`${key} critical min`}
                              className="threshold-input"
                              type="number"
                              step="any"
                              value={row.critical_min}
                              onChange={(e) => {
                                updateThresholdField(
                                  key,
                                  "critical_min",
                                  e.target.value,
                                );
                              }}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`${key} warn min`}
                              className="threshold-input"
                              type="number"
                              step="any"
                              value={row.warn_min}
                              onChange={(e) => {
                                updateThresholdField(
                                  key,
                                  "warn_min",
                                  e.target.value,
                                );
                              }}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`${key} warn max`}
                              className="threshold-input"
                              type="number"
                              step="any"
                              value={row.warn_max}
                              onChange={(e) => {
                                updateThresholdField(
                                  key,
                                  "warn_max",
                                  e.target.value,
                                );
                              }}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`${key} critical max`}
                              className="threshold-input"
                              type="number"
                              step="any"
                              value={row.critical_max}
                              onChange={(e) => {
                                updateThresholdField(
                                  key,
                                  "critical_max",
                                  e.target.value,
                                );
                              }}
                            />
                          </td>
                          <td>
                            <input
                              aria-label={`${key} hysteresis`}
                              className="threshold-input"
                              type="number"
                              step="any"
                              value={row.hysteresis}
                              onChange={(e) => {
                                updateThresholdField(
                                  key,
                                  "hysteresis",
                                  e.target.value,
                                );
                              }}
                            />
                          </td>
                        </tr>
                      );
                    },
                  )}
                </tbody>
              </table>
            </div>

            <div className="form-submit-row">
              <button
                type="submit"
                className="btn btn-primary"
                disabled={saving || !(validation?.valid ?? false)}
              >
                {saving ? "Saving..." : "Save profile changes"}
              </button>
            </div>
          </div>
        </form>
      ) : null}
    </section>
  );
}
