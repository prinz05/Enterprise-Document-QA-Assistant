import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { readLinkToken } from "../invite.js";
import AuthBackdrop from "./AuthBackdrop.jsx";
import PasswordField from "./PasswordField.jsx";
import ThemeToggle from "./ThemeToggle.jsx";

export default function AuthScreen({ onSignedIn }) {
  const [inviteToken] = useState(() => readLinkToken(window.location.search, "invite"));
  const invite = inviteToken ? { token: inviteToken } : null;
  const [verifyToken] = useState(() => readLinkToken(window.location.search, "verify"));
  const [resetToken] = useState(() => readLinkToken(window.location.search, "reset"));
  const [mode, setMode] = useState(resetToken ? "reset" : invite ? "register" : "login");
  const [email, setEmail] = useState("");
  const [lockedEmail, setLockedEmail] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [allowRegistration, setAllowRegistration] = useState(true);
  const isLogin = mode === "login";

  useEffect(() => {
    if (!inviteToken) return;
    api
      .inviteDetails(inviteToken)
      .then((d) => {
        setEmail(d.email);
        setLockedEmail(true);
      })
      .catch((err) => setError(err.message));
  }, [inviteToken]);

  const verifying = useRef(false);

  useEffect(() => {
    if (!verifyToken || verifying.current) return; // links work once, and onSignedIn changes every render
    verifying.current = true;
    // Clicking the emailed link confirms the address and signs the user in.
    window.history.replaceState({}, "", window.location.pathname);
    api
      .verifyEmail(verifyToken)
      .then((res) => onSignedIn(res.access_token, res.user))
      .catch((err) => setError(err.message));
  }, [verifyToken, onSignedIn]);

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
    setNotice("");
    setBusy(true);
    try {
      if (mode === "forgot") {
        setNotice((await api.forgotPassword(email)).detail);
        return;
      }
      if (mode === "reset") {
        const res = await api.resetPassword(resetToken, password);
        window.history.replaceState({}, "", window.location.pathname);
        onSignedIn(res.access_token, res.user);
        return;
      }
      if (mode === "register") {
        const res = await api.register(email, password, invite?.token);
        if (!res.access_token) {
          setNotice(res.detail); // verification required: nothing to sign in to yet
          return;
        }
        if (invite) window.history.replaceState({}, "", window.location.pathname);
        onSignedIn(res.access_token, res.user);
        return;
      }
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
  if (mode === "forgot") subtitle = "Enter your email and we will send you a link to reset your password.";
  else if (mode === "reset") subtitle = "Choose a new password.";
  else if (!isLogin)
    subtitle = invite ? "You've been invited. Choose a password to create your account." : "Create an account.";

  return (
    <div className="auth">
      <AuthBackdrop />
      <ThemeToggle className="corner" />
      <form className="auth-card" onSubmit={submit}>
        <h1>Enterprise Document Q&amp;A</h1>
        <p className="muted">{subtitle}</p>
        {mode !== "reset" && (
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              value={email}
              readOnly={!isLogin && lockedEmail}
              onChange={(e) => setEmail(e.target.value)}
              required
            />
          </label>
        )}
        {mode !== "forgot" && (
          <PasswordField
            label={mode === "reset" ? "New password" : "Password"}
            value={password}
            onChange={setPassword}
            autoComplete={isLogin ? "current-password" : "new-password"}
          />
        )}
        {notice && (
          <div className="notice" role="status">
            {notice}
          </div>
        )}
        {error && (
          <div className="error inline" role="alert">
            {error}
          </div>
        )}
        <button className="primary" type="submit" disabled={busy}>
          {busy
            ? "Please wait…"
            : { login: "Sign in", register: "Create account", forgot: "Send reset link", reset: "Set new password" }[
                mode
              ]}
        </button>
        {isLogin && (
          <button
            type="button"
            className="link center"
            onClick={() => {
              setMode("forgot");
              setError("");
              setNotice("");
            }}
          >
            Forgot your password?
          </button>
        )}
        {mode === "forgot" || mode === "reset" ? (
          <button
            type="button"
            className="link center"
            onClick={() => {
              setMode("login");
              setError("");
              setNotice("");
            }}
          >
            Back to sign in
          </button>
        ) : canRegister ? (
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
