import { useEffect, useRef, useState } from "react";

export interface ConfirmDialogProps {
  open: boolean;
  title: string;
  description: string;
  safetyNotice?: string;
  confirmLabel: string;
  cancelLabel?: string;
  busy?: boolean;
  showNoteInput?: boolean;
  noteLabel?: string;
  notePlaceholder?: string;
  onConfirm: (note: string | null) => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  open,
  title,
  description,
  safetyNotice,
  confirmLabel,
  cancelLabel = "Cancel",
  busy = false,
  showNoteInput = false,
  noteLabel = "Optional note",
  notePlaceholder = "Add verification details (max 500 characters)",
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const [note, setNote] = useState("");
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) {
      setNote("");
      return;
    }
    cancelBtnRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        onCancel();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [open, busy, onCancel]);

  if (!open) {
    return null;
  }

  return (
    <div
      className="dialog-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) {
          onCancel();
        }
      }}
    >
      <div
        className="dialog-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        aria-describedby="confirm-dialog-desc"
      >
        <h2 id="confirm-dialog-title" className="dialog-title">
          {title}
        </h2>
        <p id="confirm-dialog-desc" className="dialog-description">
          {description}
        </p>

        {safetyNotice ? (
          <div className="alert alert-warning" role="note">
            {safetyNotice}
          </div>
        ) : null}

        {showNoteInput ? (
          <div className="form-field">
            <label htmlFor="confirm-dialog-note">{noteLabel}</label>
            <textarea
              id="confirm-dialog-note"
              rows={3}
              maxLength={500}
              value={note}
              onChange={(e) => {
                setNote(e.target.value);
              }}
              disabled={busy}
              placeholder={notePlaceholder}
            />
          </div>
        ) : null}

        <div className="dialog-actions">
          <button
            ref={cancelBtnRef}
            type="button"
            className="btn btn-secondary"
            onClick={onCancel}
            disabled={busy}
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => {
              const trimmed = note.trim();
              onConfirm(trimmed.length > 0 ? trimmed : null);
            }}
          >
            {busy ? "Recording..." : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
