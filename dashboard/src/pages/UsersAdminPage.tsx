import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiClientError } from "../api/client";
import { canManageUsers, getRoleLabel } from "../auth/permissions";
import { useAuth } from "../auth/useAuth";
import { StateNotice } from "../components/StateNotice";
import type {
  MotorListItemResponse,
  UserRole,
  UserSummary,
} from "../types/api";

type LoadState = "loading" | "ready" | "error";

const USERNAME_REGEX = /^[a-zA-Z0-9_.-]{3,64}$/;

export function UsersAdminPage() {
  const { apiClient, user: currentUser } = useAuth();
  const allowed = currentUser ? canManageUsers(currentUser.role) : false;

  const [users, setUsers] = useState<UserSummary[]>([]);
  const [motors, setMotors] = useState<MotorListItemResponse[]>([]);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyUserId, setBusyUserId] = useState<number | null>(null);

  // Create user form state
  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<UserRole>("operator");
  const [newAllDevices, setNewAllDevices] = useState(true);
  const [newDeviceIds, setNewDeviceIds] = useState<string[]>([]);
  const [creating, setCreating] = useState(false);

  // Edit user panel state
  const [editingUser, setEditingUser] = useState<UserSummary | null>(null);
  const [editRole, setEditRole] = useState<UserRole>("operator");
  const [editActive, setEditActive] = useState(true);
  const [editPassword, setEditPassword] = useState("");
  const [editAllDevices, setEditAllDevices] = useState(true);
  const [editDeviceIds, setEditDeviceIds] = useState<string[]>([]);

  const loadData = useCallback(
    async (signal?: AbortSignal) => {
      if (!allowed) {
        setLoadState("ready");
        return;
      }
      setLoadState("loading");
      setErrorMessage(null);
      try {
        const [usersPage, motorsList] = await Promise.all([
          apiClient.listUsers({ limit: 200 }, signal),
          apiClient.listMotors(undefined, signal),
        ]);
        if (signal?.aborted) {
          return;
        }
        setUsers(usersPage.items);
        setMotors(motorsList);
        setLoadState("ready");
      } catch (err: unknown) {
        if (signal?.aborted) {
          return;
        }
        setErrorMessage(
          err instanceof ApiClientError
            ? err.message
            : "Failed to load user accounts.",
        );
        setLoadState("error");
      }
    },
    [apiClient, allowed],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadData(controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadData]);

  if (!allowed) {
    return (
      <section className="page-section" aria-labelledby="users-heading">
        <h1 id="users-heading">User Management</h1>
        <StateNotice
          variant="error"
          title="Administrator access required"
          message="Only administrators can manage user accounts and device permissions."
        />
      </section>
    );
  }

  const toggleSelection = (
    list: string[],
    deviceId: string,
    setter: (next: string[]) => void,
  ) => {
    if (list.includes(deviceId)) {
      setter(list.filter((id) => id !== deviceId));
    } else {
      setter([...list, deviceId]);
    }
  };

  const handleCreateUser = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setActionError(null);
    setActionFeedback(null);

    const trimmedUser = newUsername.trim();
    if (!USERNAME_REGEX.test(trimmedUser)) {
      setActionError(
        "Username must be 3-64 characters using letters, numbers, '.', '_', or '-'.",
      );
      return;
    }
    if (newPassword.length < 8) {
      setActionError("Password must be at least 8 characters.");
      return;
    }

    setCreating(true);
    try {
      const created = await apiClient.createUser({
        username: trimmedUser,
        password: newPassword,
        role: newRole,
        is_active: true,
        permitted_device_ids:
          newRole !== "admin" && !newAllDevices ? newDeviceIds : null,
      });
      setUsers((prev) => [...prev, created]);
      setNewUsername("");
      setNewPassword("");
      setNewRole("operator");
      setNewAllDevices(true);
      setNewDeviceIds([]);
      setActionFeedback(`Created user '${created.username}'.`);
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to create user.",
      );
    } finally {
      setCreating(false);
    }
  };

  const openEdit = (target: UserSummary) => {
    setEditingUser(target);
    setEditRole(target.role);
    setEditActive(target.is_active);
    setEditPassword("");
    setEditAllDevices(target.all_devices_access);
    setEditDeviceIds(target.permitted_device_ids);
    setActionError(null);
    setActionFeedback(null);
  };

  const handleSaveEdit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!editingUser) {
      return;
    }
    setActionError(null);
    setActionFeedback(null);

    if (editPassword.length > 0 && editPassword.length < 8) {
      setActionError("Replacement password must be at least 8 characters.");
      return;
    }

    setBusyUserId(editingUser.id);
    try {
      const updated = await apiClient.updateUser(editingUser.id, {
        role: editRole,
        is_active: editActive,
        password: editPassword.length > 0 ? editPassword : null,
        all_devices_access: editRole === "admin" ? true : editAllDevices,
        permitted_device_ids:
          editRole !== "admin" && !editAllDevices ? editDeviceIds : null,
      });
      setUsers((prev) =>
        prev.map((u) => (u.id === updated.id ? updated : u)),
      );
      setEditingUser(null);
      setActionFeedback(`Updated user '${updated.username}'.`);
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to update user.",
      );
    } finally {
      setBusyUserId(null);
    }
  };

  const handleQuickToggleActive = async (target: UserSummary) => {
    setBusyUserId(target.id);
    setActionError(null);
    setActionFeedback(null);
    try {
      const updated = await apiClient.updateUser(target.id, {
        is_active: !target.is_active,
      });
      setUsers((prev) =>
        prev.map((u) => (u.id === updated.id ? updated : u)),
      );
      setActionFeedback(
        `${updated.username} is now ${updated.is_active ? "active" : "deactivated"}.`,
      );
    } catch (err: unknown) {
      setActionError(
        err instanceof ApiClientError
          ? err.message
          : "Failed to update user status.",
      );
    } finally {
      setBusyUserId(null);
    }
  };

  return (
    <section className="page-section" aria-labelledby="users-heading">
      <div className="page-header">
        <div>
          <h1 id="users-heading">User Management</h1>
          <p className="page-subtitle">
            Create accounts, assign RBAC roles, scope device access, and
            activate or deactivate users.
          </p>
        </div>

        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => {
            void loadData();
          }}
          disabled={loadState === "loading"}
        >
          Refresh
        </button>
      </div>

      {actionFeedback ? (
        <div className="alert alert-success" role="status">
          {actionFeedback}
        </div>
      ) : null}

      {actionError ? (
        <div className="alert alert-error" role="alert">
          <strong>Error:</strong> {actionError}
        </div>
      ) : null}

      {loadState === "loading" ? (
        <StateNotice
          variant="loading"
          title="Loading users"
          message="Fetching user accounts and motor permissions..."
        />
      ) : null}

      {loadState === "error" ? (
        <StateNotice
          variant="error"
          title="Unable to load users"
          message={errorMessage ?? "Could not fetch users."}
          onRetry={() => {
            void loadData();
          }}
        />
      ) : null}

      {loadState === "ready" ? (
        <>
          <div className="panel">
            <h2>Accounts ({users.length})</h2>
            {users.length === 0 ? (
              <StateNotice
                variant="empty"
                title="No users found"
                message="Create a user account below."
              />
            ) : (
              <div className="table-scroll">
                <table className="data-table" aria-label="User accounts table">
                  <thead>
                    <tr>
                      <th scope="col">ID</th>
                      <th scope="col">Username</th>
                      <th scope="col">Role</th>
                      <th scope="col">Status</th>
                      <th scope="col">Device scope</th>
                      <th scope="col">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {users.map((u) => {
                      const isSelf = currentUser?.id === u.id;
                      return (
                        <tr key={u.id}>
                          <td>{u.id}</td>
                          <td>
                            <strong>{u.username}</strong>
                            {isSelf ? " (you)" : ""}
                          </td>
                          <td>
                            <span className={`role-badge role-badge--${u.role}`}>
                              {getRoleLabel(u.role)}
                            </span>
                          </td>
                          <td>
                            <span
                              className={`status-badge ${
                                u.is_active
                                  ? "status-badge--online"
                                  : "status-badge--offline"
                              }`}
                            >
                              {u.is_active ? "Active" : "Inactive"}
                            </span>
                          </td>
                          <td>
                            {u.role === "admin" || u.all_devices_access
                              ? "All devices"
                              : u.permitted_device_ids.length > 0
                                ? u.permitted_device_ids.join(", ")
                                : "None"}
                          </td>
                          <td className="nowrap">
                            <div className="table-actions">
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => {
                                  openEdit(u);
                                }}
                              >
                                Edit
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                disabled={
                                  busyUserId === u.id || (isSelf && u.is_active)
                                }
                                title={
                                  isSelf && u.is_active
                                    ? "Administrators cannot deactivate themselves"
                                    : undefined
                                }
                                onClick={() => {
                                  void handleQuickToggleActive(u);
                                }}
                              >
                                {u.is_active ? "Deactivate" : "Activate"}
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          {editingUser ? (
            <form
              className="panel"
              aria-labelledby="edit-user-heading"
              onSubmit={(e) => {
                void handleSaveEdit(e);
              }}
            >
              <div className="panel-header">
                <h2 id="edit-user-heading">
                  Edit User: {editingUser.username}
                </h2>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setEditingUser(null);
                  }}
                >
                  Cancel
                </button>
              </div>

              <div className="nameplate-grid">
                <div className="form-field">
                  <label htmlFor="edit-user-role">Role</label>
                  <select
                    id="edit-user-role"
                    value={editRole}
                    onChange={(e) => {
                      setEditRole(e.target.value as UserRole);
                    }}
                  >
                    <option value="operator">Operator</option>
                    <option value="engineer">Engineer</option>
                    <option value="admin">Administrator</option>
                  </select>
                </div>

                <div className="form-field">
                  <label htmlFor="edit-user-password">
                    New password (optional)
                  </label>
                  <input
                    id="edit-user-password"
                    type="password"
                    minLength={8}
                    value={editPassword}
                    onChange={(e) => {
                      setEditPassword(e.target.value);
                    }}
                    placeholder="Leave blank to keep current"
                  />
                </div>

                <div className="form-field checkbox-field">
                  <label>
                    <input
                      type="checkbox"
                      checked={editActive}
                      disabled={currentUser?.id === editingUser.id}
                      onChange={(e) => {
                        setEditActive(e.target.checked);
                      }}
                    />
                    Account active
                  </label>
                </div>

                {editRole !== "admin" ? (
                  <div className="form-field checkbox-field">
                    <label>
                      <input
                        type="checkbox"
                        checked={editAllDevices}
                        onChange={(e) => {
                          setEditAllDevices(e.target.checked);
                        }}
                      />
                      All devices access
                    </label>
                  </div>
                ) : null}
              </div>

              {editRole !== "admin" && !editAllDevices && motors.length > 0 ? (
                <fieldset className="device-checklist">
                  <legend>Permitted devices</legend>
                  <div className="device-check-grid">
                    {motors.map((m) => (
                      <label key={m.device_id} className="device-check-item">
                        <input
                          type="checkbox"
                          checked={editDeviceIds.includes(m.device_id)}
                          onChange={() => {
                            toggleSelection(
                              editDeviceIds,
                              m.device_id,
                              setEditDeviceIds,
                            );
                          }}
                        />
                        {m.device_id} ({m.name})
                      </label>
                    ))}
                  </div>
                </fieldset>
              ) : null}

              <div className="form-submit-row">
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={busyUserId === editingUser.id}
                >
                  {busyUserId === editingUser.id
                    ? "Saving..."
                    : "Save user changes"}
                </button>
              </div>
            </form>
          ) : null}

          <form
            className="panel"
            aria-labelledby="create-user-heading"
            onSubmit={(e) => {
              void handleCreateUser(e);
            }}
          >
            <h2 id="create-user-heading">Create User Account</h2>
            <div className="nameplate-grid">
              <div className="form-field">
                <label htmlFor="create-username">Username</label>
                <input
                  id="create-username"
                  type="text"
                  required
                  value={newUsername}
                  onChange={(e) => {
                    setNewUsername(e.target.value);
                  }}
                  placeholder="e.g. operator2"
                />
              </div>

              <div className="form-field">
                <label htmlFor="create-password">Password (min 8 chars)</label>
                <input
                  id="create-password"
                  type="password"
                  required
                  value={newPassword}
                  onChange={(e) => {
                    setNewPassword(e.target.value);
                  }}
                  placeholder="Enter initial password"
                />
              </div>

              <div className="form-field">
                <label htmlFor="create-role">Role</label>
                <select
                  id="create-role"
                  value={newRole}
                  onChange={(e) => {
                    setNewRole(e.target.value as UserRole);
                  }}
                >
                  <option value="operator">Operator</option>
                  <option value="engineer">Engineer</option>
                  <option value="admin">Administrator</option>
                </select>
              </div>

              {newRole !== "admin" ? (
                <div className="form-field checkbox-field">
                  <label>
                    <input
                      type="checkbox"
                      checked={newAllDevices}
                      onChange={(e) => {
                        setNewAllDevices(e.target.checked);
                      }}
                    />
                    All devices access
                  </label>
                </div>
              ) : null}
            </div>

            {newRole !== "admin" && !newAllDevices && motors.length > 0 ? (
              <fieldset className="device-checklist">
                <legend>Permitted devices</legend>
                <div className="device-check-grid">
                  {motors.map((m) => (
                    <label key={m.device_id} className="device-check-item">
                      <input
                        type="checkbox"
                        checked={newDeviceIds.includes(m.device_id)}
                        onChange={() => {
                          toggleSelection(
                            newDeviceIds,
                            m.device_id,
                            setNewDeviceIds,
                          );
                        }}
                      />
                      {m.device_id} ({m.name})
                    </label>
                  ))}
                </div>
              </fieldset>
            ) : null}

            <div className="form-submit-row">
              <button
                type="submit"
                className="btn btn-primary"
                disabled={creating}
              >
                {creating ? "Creating..." : "Create user"}
              </button>
            </div>
          </form>
        </>
      ) : null}
    </section>
  );
}
