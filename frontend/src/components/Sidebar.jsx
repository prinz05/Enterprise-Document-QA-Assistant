import { useRef, useState } from "react";
import { firstName } from "../format.js";

function DocumentItem({ doc, isOwner, onDelete, onSetVisibility }) {
  const shared = doc.visibility === "shared";
  return (
    <li className="doc-item">
      <div className="doc-main">
        <span className="doc" title={doc.filename}>
          {doc.filename}
        </span>
        <span className="doc-meta muted">
          {doc.status === "processing" && <span className="badge processing">Indexing…</span>}
          {doc.status === "failed" && (
            <span className="badge failed" title={doc.error || "Indexing failed"}>
              Failed
            </span>
          )}
          {doc.status === "ready" && <>{doc.num_chunks} chunks · </>}
          {isOwner ? (shared ? "shared" : "private") : `shared by ${doc.owner_email}`}
        </span>
        {doc.status === "failed" && doc.error && <span className="doc-error">{doc.error}</span>}
      </div>
      {isOwner && (
        <div className="doc-actions">
          {doc.status !== "failed" && (
            <button
              className="tiny"
              onClick={() => onSetVisibility(doc.id, shared ? "private" : "shared")}
              title={shared ? "Make private: only you can search it" : "Share: everyone signed in can search it"}
            >
              {shared ? "Unshare" : "Share"}
            </button>
          )}
          <button className="icon" onClick={() => onDelete(doc.id)} aria-label={`Delete ${doc.filename}`}>
            ×
          </button>
        </div>
      )}
    </li>
  );
}

export default function Sidebar({
  user,
  conversations,
  documents,
  activeId,
  onSelect,
  onNew,
  onDeleteConversation,
  onUpload,
  onDeleteDocument,
  onSetVisibility,
  onSignOut,
  onOpenAdmin,
  onChangePassword,
}) {
  const fileRef = useRef(null);
  const [uploading, setUploading] = useState(false);
  const [shareUploads, setShareUploads] = useState(false);

  async function handleFiles(e) {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploading(true);
    await onUpload(files, shareUploads ? "shared" : "private");
    setUploading(false);
    e.target.value = "";
  }

  const mine = documents.filter((d) => d.owner_id === user.id);
  const others = documents.filter((d) => d.owner_id !== user.id);

  return (
    <aside className="sidebar">
      <div className="account">
        <span className="muted">{firstName(user.email)}</span>
        <div className="account-actions">
          <button className="link" onClick={onChangePassword}>
            Password
          </button>
          <button className="link" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </div>
      {user.is_admin && (
        <button className="admin-link" onClick={onOpenAdmin}>
          Admin panel
        </button>
      )}

      <button className="primary" onClick={onNew}>
        + New chat
      </button>

      <h2>Conversations</h2>
      <ul className="list">
        {conversations.length === 0 && <li className="muted">No conversations yet</li>}
        {conversations.map((c) => (
          <li key={c.id} className={c.id === activeId ? "active" : ""}>
            <button className="link" onClick={() => onSelect(c.id)} title={c.title}>
              {c.title}
            </button>
            <button className="icon" onClick={() => onDeleteConversation(c.id)} aria-label="Delete conversation">
              ×
            </button>
          </li>
        ))}
      </ul>

      <h2>My documents</h2>
      <input
        ref={fileRef}
        type="file"
        multiple
        accept=".pdf,.docx,.md,.markdown,.txt"
        hidden
        onChange={handleFiles}
      />
      <button onClick={() => fileRef.current?.click()} disabled={uploading}>
        {uploading ? "Uploading…" : "Upload documents"}
      </button>
      <label className="checkbox">
        <input type="checkbox" checked={shareUploads} onChange={(e) => setShareUploads(e.target.checked)} />
        Share uploads with everyone
      </label>
      <ul className="list">
        {mine.length === 0 && <li className="muted">No documents yet</li>}
        {mine.map((d) => (
          <DocumentItem
            key={d.id}
            doc={d}
            isOwner
            onDelete={onDeleteDocument}
            onSetVisibility={onSetVisibility}
          />
        ))}
      </ul>

      {others.length > 0 && (
        <>
          <h2>Shared with me</h2>
          <ul className="list">
            {others.map((d) => (
              <DocumentItem key={d.id} doc={d} isOwner={false} />
            ))}
          </ul>
        </>
      )}
    </aside>
  );
}
