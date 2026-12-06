import { useEffect, useState } from "react";
import { api } from "../api.js";
import { readInvite } from "../invite.js";
import PasswordField from "./PasswordField.jsx";

export default function AuthScreen({ onSignedIn }) {
  const [invite] = useState(() => readInvite(window.location.search));
  const [mode, setMode] = useState(invite ? "register" : "login");
  const [email, setEmail] = useState(invite?.email ?? "");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [allowRegistration, setAllowRegistration] = useState(true);
  const isLogin = mode === "login";

  useEffect(() => {
    api
      .publicConfig()
      .then((c) => setAllowRegistration(c.allow_registration))
      .catch(() => {});
  }, []);

  const canRegister = allowRegistration || Boolean(invite);

  async function submit(e) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const res = isLogin ? await api.login(email, password) : await api.register(email, password, invite?.token);
      if (invite) window.history.replaceState({}, "", window.location.pathname); // the link is single-purpose
      onSignedIn(res.access_token, res.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  }

  let subtitle = "Sign in to ask questions about your documents.";
  if (!isLogin) subtitle = invite ? "You've been invited. Choose a password to create your account." : "Create an account.";

  return (
    <div className="auth">
      <form className="auth-card" onSubmit={submit}>
        <h1>Enterprise Document Q&amp;A</h1>
        <p className="muted">{subtitle}</p>
        <label>
          Email
          <input
            type="email"
            autoComplete="email"
            value={email}
            readOnly={!isLogin && Boolean(invite?.email)}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </label>
        <PasswordField
          label="Password"
          value={password}
          onChange={setPassword}
          autoComplete={isLogin ? "current-password" : "new-password"}
        />
        {error && (
          <div className="error inline" role="alert">
            {error}
          </div>
        )}
        <button className="primary" type="submit" disabled={busy}>
          {busy ? "Please wait…" : isLogin ? "Sign in" : "Create account"}
        </button>
        {canRegister ? (
          <button
            type="button"
            className="link center"
            onClick={() => {
              setMode(isLogin ? "register" : "login");
              setError("");
            }}
          >
            {isLogin ? "No account? Create one" : "Already have an account? Sign in"}
          </button>
        ) : (
          <p className="muted center-text">Accounts are by invitation. Ask an administrator for an invite link.</p>
        )}
      </form>
    </div>
  );
}
