import { useState } from "react";
import { NavLink, Outlet, useNavigate, useParams } from "react-router-dom";
import { useAuth } from "../auth/useAuth";
import {
  canAcknowledgeEvents,
  canEditMotorProfiles,
  canManageUsers,
  canRecordFaultReset,
  getRoleLabel,
} from "../auth/permissions";
import { AdvisoryBanner } from "./AdvisoryBanner";

export function AppShell() {
  const { user, logout } = useAuth();
  const { deviceId } = useParams<{ deviceId?: string }>();
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [loggingOut, setLoggingOut] = useState(false);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
      await navigate("/login", { replace: true });
    } finally {
      setLoggingOut(false);
    }
  };

  if (!user) {
    return null;
  }

  const scopeLabel = user.all_devices_access
    ? "All motors"
    : `${String(user.permitted_device_ids.length)} permitted motor(s)`;

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      <AdvisoryBanner />

      <div className="shell-body">
        <aside
          id="app-sidebar"
          className={`app-sidebar ${sidebarOpen ? "app-sidebar--open" : ""}`}
          aria-label="Primary navigation"
        >
          <div className="sidebar-brand">
            <span className="brand-badge" aria-hidden="true">
              MG
            </span>
            <div>
              <div className="brand-name">MotorGuard AI</div>
              <div className="brand-sub">Advisory Console</div>
            </div>
          </div>

          <nav className="sidebar-nav" aria-label="Dashboard sections">
            <NavLink
              to="/motors"
              end
              className={({ isActive }) =>
                `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
              }
              onClick={() => {
                setSidebarOpen(false);
              }}
            >
              Motors Overview
            </NavLink>

            {deviceId ? (
              <NavLink
                to={`/motors/${encodeURIComponent(deviceId)}`}
                className={({ isActive }) =>
                  `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
                }
                onClick={() => {
                  setSidebarOpen(false);
                }}
              >
                Live: {deviceId}
              </NavLink>
            ) : null}

            <NavLink
              to="/events"
              className={({ isActive }) =>
                `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
              }
              onClick={() => {
                setSidebarOpen(false);
              }}
            >
              Events
            </NavLink>

            <NavLink
              to="/history"
              className={({ isActive }) =>
                `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
              }
              onClick={() => {
                setSidebarOpen(false);
              }}
            >
              History
            </NavLink>

            {canEditMotorProfiles(user.role) ? (
              <NavLink
                to="/profiles"
                className={({ isActive }) =>
                  `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
                }
                onClick={() => {
                  setSidebarOpen(false);
                }}
              >
                Motor Profiles
              </NavLink>
            ) : null}

            <NavLink
              to="/reports"
              className={({ isActive }) =>
                `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
              }
              onClick={() => {
                setSidebarOpen(false);
              }}
            >
              Reports
            </NavLink>

            {canManageUsers(user.role) ? (
              <NavLink
                to="/users"
                className={({ isActive }) =>
                  `sidebar-link ${isActive ? "sidebar-link--active" : ""}`
                }
                onClick={() => {
                  setSidebarOpen(false);
                }}
              >
                User Management
              </NavLink>
            ) : null}
          </nav>

          <div className="sidebar-permissions" aria-label="Role permissions">
            <div className="sidebar-section-label">Role capabilities</div>
            <ul className="capability-list">
              <li>View permitted motors &amp; live telemetry</li>
              {canAcknowledgeEvents(user.role) ? (
                <li>Acknowledge advisory events</li>
              ) : null}
              {canRecordFaultReset(user.role) ? (
                <li>Record field fault-clear confirmations</li>
              ) : null}
              {canEditMotorProfiles(user.role) ? (
                <li>Profile threshold governance (API)</li>
              ) : null}
              {canManageUsers(user.role) ? (
                <li>User &amp; audit administration (API)</li>
              ) : null}
            </ul>
          </div>
        </aside>

        <div className="shell-content-column">
          <header className="app-header">
            <div className="header-left">
              <button
                type="button"
                className="btn btn-ghost sidebar-toggle"
                aria-expanded={sidebarOpen}
                aria-controls="app-sidebar"
                onClick={() => {
                  setSidebarOpen((prev) => !prev);
                }}
              >
                {sidebarOpen ? "Close menu" : "Menu"}
              </button>
              <div className="header-context">
                <span className="header-title">Motor Health Monitoring</span>
                <span className="header-scope">{scopeLabel}</span>
              </div>
            </div>

            <div className="header-user" aria-label="Current user session">
              <div className="user-identity">
                <span className="user-name" data-testid="header-username">
                  {user.username}
                </span>
                <span
                  className={`role-badge role-badge--${user.role}`}
                  data-testid="header-user-role"
                >
                  {getRoleLabel(user.role)}
                </span>
              </div>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => {
                  void handleLogout();
                }}
                disabled={loggingOut}
              >
                {loggingOut ? "Signing out..." : "Sign out"}
              </button>
            </div>
          </header>

          <main id="main-content" className="app-main" tabIndex={-1}>
            <Outlet />
          </main>
        </div>
      </div>
    </div>
  );
}
