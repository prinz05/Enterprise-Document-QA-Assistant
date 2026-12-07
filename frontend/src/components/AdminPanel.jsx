import { useCallback, useEffect, useState } from "react";
import { api } from "../api.js";
import { money } from "../format.js";
import ResetPasswordDialog from "./ResetPasswordDialog.jsx";
import ThemeToggle from "./ThemeToggle.jsx";

export default function AdminPanel({ currentUser, onClose }) {
  const [stats, setStats] = useState(null);
  const [users, setUsers] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [audit, setAudit] = useState([]);
  const [resetting, setResetting] = useState(null); // the user whose password is being reset
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [invite, setInvite] = useState(null); // { email, link, expires_in_hours, emailed }
  const [sendInviteEmail, setSendInviteEmail] = useState(true);

  const load = useCallback(async () => {
    try {
      const [s, u, d, a] = await Promise.all([
        api.adminStats(),
        api.adminUsers(),
        api.adminDocuments(),
        api.adminAudit(),
      ]);
      setStats(s);
      setUsers(u);
      setDocuments(d);
      setAudit(a);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function run(action, message) {
    setError("");
    setNotice("");
    try {
      await action();
      if (message) setNotice(message);
    } catch (e) {
      setError(e.message);
    }
    load();
  }

  function resetPassword(user) {
    setResetting(user);
  }

  function deleteUser(user) {
    const ok = window.confirm(
      `Delete ${user.email}?\n\nThis permanently removes their ${user.document_count} document(s) and ${user.conversation_count} conversation(s).`
    );
    if (ok) run(() => api.adminDeleteUser(user.id), `${user.email} was deleted.`);
  }

  function deleteDocument(doc) {
    if (window.confirm(`Delete "${doc.filename}" owned by ${doc.owner_email}?`)) {
      run(() => api.adminDeleteDocument(doc.id), `"${doc.filename}" was deleted.`);
    }
  }

  return (
    <main className="admin">
      <header className="chat-header admin-header">
        <h1>Admin</h1>
        <div className="header-actions">
          <ThemeToggle />
          <button onClick={onClose}>← Back to chat</button>
        </div>
      </header>

      <div className="admin-body">
        <p className="muted">
          Admins manage accounts and see document names and status. Other people&apos;s conversations and document
          text are never shown.
        </p>
        {error && (
          <div className="error" role="alert">
            {error}
          </div>
        )}
        {notice && (
          <div className="notice" role="status">
            {notice}
          </div>
        )}

        {stats && (
          <div className="stats">
            <div>
              <strong>{stats.users}</strong>
              <span>users ({stats.active_users} active, {stats.admins} admin)</span>
            </div>
            <div>
              <strong>{stats.documents}</strong>
              <span>documents ({stats.documents_ready} ready)</span>
            </div>
            <div>
              <strong>{stats.conversations}</strong>
              <span>conversations, {stats.messages} messages</span>
            </div>
            <div>
              <strong>{money(stats.cost_usd)}</strong>
              <span>
                spent ({stats.input_tokens} in / {stats.output_tokens} out tokens)
              </span>
            </div>
            <div>
              <strong>
                {stats.answers_rated_up} / {stats.answers_rated_down}
              </strong>
              <span>answers rated good / bad</span>
            </div>
          </div>
        )}

        <h2>Invite someone</h2>
        <form
          className="invite-form"
          onSubmit={async (e) => {
            e.preventDefault();
            setError("");
            setInvite(null);
            try {
              setInvite(await api.adminInvite(inviteEmail, sendInviteEmail));
              setInviteEmail("");
            } catch (err) {
              setError(err.message);
            }
          }}
        >
          <input
            type="email"
            placeholder="name@company.com"
            aria-label="Email address to invite"
            value={inviteEmail}
            onChange={(e) => setInviteEmail(e.target.value)}
            required
          />
          <label className="check">
            <input type="checkbox" checked={sendInviteEmail} onChange={(e) => setSendInviteEmail(e.target.checked)} />
            Email it to them
          </label>
          <button type="submit" className="primary">
            {sendInviteEmail ? "Invite" : "Create invite link"}
          </button>
        </form>
        {invite && (
          <div className="notice" role="status">
            {invite.emailed ? (
              <>
                We emailed an invitation to <strong>{invite.email}</strong>. You can also send them this link yourself
                (works once, valid {invite.expires_in_hours} hours):
              </>
            ) : (
              <>
                {sendInviteEmail && <strong>The email was not sent. </strong>}
                Send this link to <strong>{invite.email}</strong> (works once they sign up, valid{" "}
                {invite.expires_in_hours} hours):
              </>
            )}
            <input className="invite-link" readOnly value={invite.link} onFocus={(e) => e.target.select()} />
            <button type="button" className="tiny" onClick={() => navigator.clipboard?.writeText(invite.link)}>
              Copy link
            </button>
          </div>
        )}

        <h2>Users</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th>Docs</th>
                <th>Chats</th>
                <th>Joined</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => {
                const self = u.id === currentUser.id;
                return (
                  <tr key={u.id} className={u.is_active ? "" : "disabled-row"}>
                    <td>
                      {u.email}
                      {self && <span className="muted"> (you)</span>}
                    </td>
                    <td>{u.is_admin ? "Admin" : "User"}</td>
                    <td>{u.is_active ? "Active" : <span className="badge failed">Disabled</span>}</td>
                    <td>{u.document_count}</td>
                    <td>{u.conversation_count}</td>
                    <td>{new Date(u.created_at).toLocaleDateString()}</td>
                    <td className="row-actions">
                      <button
                        className="tiny"
                        disabled={self}
                        title={self ? "You can't change your own account" : ""}
                        onClick={() =>
                          run(() => api.adminUpdateUser(u.id, { is_active: !u.is_active }))
                        }
                      >
                        {u.is_active ? "Disable" : "Enable"}
                      </button>
                      <button
                        className="tiny"
                        disabled={self}
                        title={self ? "You can't change your own account" : ""}
                        onClick={() => run(() => api.adminUpdateUser(u.id, { is_admin: !u.is_admin }))}
                      >
                        {u.is_admin ? "Remove admin" : "Make admin"}
                      </button>
                      <button className="tiny" onClick={() => resetPassword(u)}>
                        Reset password
                      </button>
                      <button className="tiny danger" disabled={self} onClick={() => deleteUser(u)}>
                        Delete
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <h2>All documents</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>File</th>
                <th>Owner</th>
                <th>Visibility</th>
                <th>Status</th>
                <th>Chunks</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {documents.length === 0 && (
                <tr>
                  <td colSpan={6} className="muted">
                    No documents yet
                  </td>
                </tr>
              )}
              {documents.map((d) => (
                <tr key={d.id}>
                  <td>{d.filename}</td>
                  <td>{d.owner_email}</td>
                  <td>{d.visibility}</td>
                  <td>{d.status}</td>
                  <td>{d.num_chunks}</td>
                  <td className="row-actions">
                    <button className="tiny danger" onClick={() => deleteDocument(d)}>
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <h2>Recent admin activity</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Admin</th>
                <th>Action</th>
                <th>Target</th>
              </tr>
            </thead>
            <tbody>
              {audit.map((e, i) => (
                <tr key={i}>
                  <td>{new Date(e.at).toLocaleString()}</td>
                  <td>{e.actor}</td>
                  <td>{e.action}</td>
                  <td>{e.target}</td>
                </tr>
              ))}
              {audit.length === 0 && (
                <tr>
                  <td colSpan={4} className="muted">
                    Nothing yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
      {resetting && (
        <ResetPasswordDialog
          email={resetting.email}
          onClose={() => setResetting(null)}
          onSubmit={async (password) => {
            await api.adminResetPassword(resetting.id, password);
            setNotice(`Password changed for ${resetting.email}.`);
            load();
          }}
        />
      )}
    </main>
  );
}
