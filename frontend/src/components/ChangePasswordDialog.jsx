import { useState } from "react";
import { api } from "../api.js";
import PasswordField from "./PasswordField.jsx";

export default function ChangePasswordDialog({ onClose, onSignOutEverywhere }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e) {
    e.preventDefault();
    setError("");
    if (next !== confirm) {
      setError("The new passwords don't match.");
      return;
    }
    setBusy(true);
    try {
      await api.changePassword(current, next); // other sign-ins end; the response refreshes this one's cookie
      setDone(true);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form className="auth-card modal" onSubmit={submit} role="dialog" aria-modal="true" aria-label="Change password">
        <h1>Change password</h1>
        {done ? (
          <>
            <div className="notice" role="status">
              Password changed. You were signed out on your other devices.
            </div>
            <button type="button" className="primary" onClick={onClose}>
              Close
            </button>
          </>
        ) : (
          <>
            <PasswordField
              label="Current password"
              value={current}
              onChange={setCurrent}
              autoComplete="current-password"
              minLength={1}
              autoFocus
            />
            <PasswordField
              label="New password (8+ characters)"
              value={next}
              onChange={setNext}
              autoComplete="new-password"
            />
            <PasswordField
              label="Repeat new password"
              value={confirm}
              onChange={setConfirm}
              autoComplete="new-password"
            />
            {error && (
              <div className="error inline" role="alert">
                {error}
              </div>
            )}
            <button className="primary" type="submit" disabled={busy}>
              {busy ? "Please wait…" : "Change password"}
            </button>
            <button type="button" className="link center" onClick={onClose}>
              Cancel
            </button>
            <hr className="divider" />
            <button
              type="button"
              className="link center danger"
              onClick={() => {
                if (window.confirm("Sign out on every device, including this one?")) onSignOutEverywhere();
              }}
            >
              Sign out on all devices
            </button>
          </>
        )}
      </form>
    </div>
  );
}
