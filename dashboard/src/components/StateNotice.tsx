import type { ReactNode } from "react";

export type StateNoticeVariant = "loading" | "empty" | "error";

export interface StateNoticeProps {
  variant: StateNoticeVariant;
  title: string;
  message: string;
  onRetry?: () => void;
  retryLabel?: string;
  action?: ReactNode;
}

export function StateNotice({
  variant,
  title,
  message,
  onRetry,
  retryLabel = "Retry",
  action,
}: StateNoticeProps) {
  const role = variant === "error" ? "alert" : "status";
  return (
    <div
      className={`state-notice state-notice--${variant}`}
      role={role}
      aria-live={variant === "error" ? "assertive" : "polite"}
    >
      <div className="state-notice-body">
        {variant === "loading" ? (
          <span className="spinner" aria-hidden="true" />
        ) : null}
        <div>
          <h2 className="state-notice-title">{title}</h2>
          <p className="state-notice-message">{message}</p>
        </div>
      </div>
      {onRetry || action ? (
        <div className="state-notice-actions">
          {onRetry ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={onRetry}
            >
              {retryLabel}
            </button>
          ) : null}
          {action}
        </div>
      ) : null}
    </div>
  );
}
