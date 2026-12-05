import { useRef, useState } from "react";

export default function Sidebar({
  conversations,
  documents,
  activeId,
  onSelect,
  onNew,
  onDeleteConversation,
  onUpload,
  onDeleteDocument,
}) {
  const fileRef = useRef(null);
  const [uploading, setUploading] = useState(false);

  async function handleFiles(e) {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    setUploading(true);
    await onUpload(files);
    setUploading(false);
    e.target.value = "";
  }

  return (
    <aside className="sidebar">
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

      <h2>Documents</h2>
      <input
        ref={fileRef}
        type="file"
        multiple
        accept=".pdf,.docx,.md,.markdown,.txt"
        hidden
        onChange={handleFiles}
      />
      <button onClick={() => fileRef.current?.click()} disabled={uploading}>
        {uploading ? "Indexing…" : "Upload documents"}
      </button>
      <ul className="list">
        {documents.length === 0 && <li className="muted">No documents indexed</li>}
        {documents.map((d) => (
          <li key={d.id}>
            <span className="doc" title={d.filename}>
              {d.filename}
              <small className="muted"> · {d.num_chunks} chunks</small>
            </span>
            <button className="icon" onClick={() => onDeleteDocument(d.id)} aria-label="Delete document">
              ×
            </button>
          </li>
        ))}
      </ul>
    </aside>
  );
}
