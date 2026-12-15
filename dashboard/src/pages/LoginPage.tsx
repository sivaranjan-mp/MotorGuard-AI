import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { AdvisoryBanner } from "../components/AdvisoryBanner";

interface LocationState {
  from?: { pathname?: string };
}

export function LoginPage() {
  const { status, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const state = location.state as LocationState | null;
  const redirectTo = state?.from?.pathname ?? "/motors";

  if (status === "authenticated") {
    return <Navigate to={redirectTo} replace />;
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedUser = username.trim();
    if (!trimmedUser || !password) {
      setErrorMessage("Enter both username and password.");
      return;
    }

    setSubmitting(true);
    setErrorMessage(null);
    try {
      await login(trimmedUser, password);
      await navigate(redirectTo, { replace: true });
    } catch (err: unknown) {
      if (err instanceof ApiClientError) {
        if (err.status === 429) {
          setErrorMessage(
            "Too many login attempts. Please wait briefly and try again.",
          );
        } else {
          setErrorMessage(err.message);
        }
      } else {
        setErrorMessage(
          "Unable to reach the MotorGuard backend. Check server status and try again.",
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="login-page">
      <AdvisoryBanner />
      <main className="login-main" id="main-content">
        <section className="login-card" aria-labelledby="login-heading">
          <div className="login-brand">
            <span className="brand-badge" aria-hidden="true">
              MG
            </span>
            <div>
              <h1 id="login-heading">MotorGuard AI</h1>
              <p className="login-subtitle">
                Industrial Motor Health Monitoring Console
              </p>
            </div>
          </div>

          {errorMessage ? (
            <div className="alert alert-error" role="alert">
              <strong>Sign-in failed:</strong> {errorMessage}
            </div>
          ) : null}

          <form
            className="login-form"
            onSubmit={(e) => {
              void handleSubmit(e);
            }}
            noValidate
          >
            <div className="form-field">
              <label htmlFor="login-username">Username</label>
              <input
                id="login-username"
                name="username"
                type="text"
                autoComplete="username"
                required
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value);
                }}
                disabled={submitting}
                placeholder="operator or engineer username"
              />
            </div>

            <div className="form-field">
              <label htmlFor="login-password">Password</label>
              <input
                id="login-password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                }}
                disabled={submitting}
                placeholder="Enter password"
              />
            </div>

            <button
              type="submit"
              className="btn btn-primary btn-full"
              disabled={submitting}
            >
              {submitting ? "Signing in..." : "Sign in"}
            </button>
          </form>

          <p className="login-footnote">
            Sessions use in-memory access tokens with automatic rotation. Access
            is restricted to authorized motors per your account role.
          </p>
        </section>
      </main>
    </div>
  );
}
