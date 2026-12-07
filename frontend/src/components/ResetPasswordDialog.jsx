import { useState } from "react";
import PasswordField from "./PasswordField.jsx";

/** Admin sets a new password for someone else. Masked, with a repeat field, unlike window.prompt. */
export default function ResetPasswordDialog({ email, onSubmit, onClose }) {
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setError("");
    if (password !== confirm) {
      setError("The passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await onSubmit(password);
      onClose();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form className="auth-card modal" onSubmit={submit} role="dialog" aria-modal="true" aria-label="Reset password">
        <h1>Reset password</h1>
        <p className="muted">
          Set a new password for <strong>{email}</strong>. They will be signed out everywhere and must sign in again.
        </p>
        <PasswordField
          label="New password (8+ characters)"
          value={password}
          onChange={setPassword}
          autoComplete="new-password"
          autoFocus
        />
        <PasswordField label="Repeat new password" value={confirm} onChange={setConfirm} autoComplete="new-password" />
        {error && (
          <div className="error inline" role="alert">
            {error}
          </div>
        )}
        <button className="primary" type="submit" disabled={busy}>
          {busy ? "Please wait…" : "Reset password"}
        </button>
        <button type="button" className="link center" onClick={onClose}>
          Cancel
        </button>
      </form>
    </div>
  );
}
