import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import Sidebar from "./components/Sidebar.jsx";
import ChatMessage from "./components/ChatMessage.jsx";

const SUGGESTIONS = [
  "How many PTO days can I carry over?",
  "What is the minimum password length?",
  "Can I fly business class?",
];

export default function App() {
  const [conversations, setConversations] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const bottomRef = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const [convs, docs] = await Promise.all([api.listConversations(), api.listDocuments()]);
      setConversations(convs);
      setDocuments(docs);
    } catch (e) {
      setError(`Backend unreachable: ${e.message}`);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, busy]);

  async function openConversation(id) {
    setActiveId(id);
    setError("");
    try {
      setMessages(await api.getMessages(id));
    } catch (e) {
      setError(e.message);
    }
  }

  function newConversation() {
    setActiveId(null);
    setMessages([]);
    setError("");
  }

  async function deleteConversation(id) {
    await api.deleteConversation(id);
    if (id === activeId) newConversation();
    refresh();
  }

  async function send(question) {
    const text = (question ?? input).trim();
    if (!text || busy) return;
    setInput("");
    setError("");
    setBusy(true);
    setMessages((m) => [...m, { id: `tmp-${Date.now()}`, role: "user", content: text }]);
    try {
      const res = await api.chat(text, activeId);
      setActiveId(res.conversation_id);
      setMessages((m) => [
        ...m,
        {
          id: res.message_id,
          role: "assistant",
          content: res.answer,
          citations: res.citations,
          latency_ms: res.latency_ms,
          input_tokens: res.usage.input_tokens,
          output_tokens: res.usage.output_tokens,
          cost_usd: res.usage.cost_usd,
          rewritten_query: res.rewritten_query,
        },
      ]);
      refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  async function upload(files) {
    setError("");
    try {
      await api.uploadDocuments(files);
      refresh();
    } catch (e) {
      setError(`Upload failed: ${e.message}`);
    }
  }

  async function removeDocument(id) {
    await api.deleteDocument(id);
    refresh();
  }

  return (
    <div className="layout">
      <Sidebar
        conversations={conversations}
        documents={documents}
        activeId={activeId}
        onSelect={openConversation}
        onNew={newConversation}
        onDeleteConversation={deleteConversation}
        onUpload={upload}
        onDeleteDocument={removeDocument}
      />
      <main className="chat">
        <header className="chat-header">
          <h1>Enterprise Document Q&amp;A</h1>
          <span className="muted">Answers grounded in your documents, with citations</span>
        </header>

        <section className="messages">
          {messages.length === 0 && (
            <div className="empty">
              <p>
                {documents.length === 0
                  ? "Upload PDF, DOCX, Markdown or text files in the sidebar, then ask a question."
                  : `Ask anything about your ${documents.length} indexed document(s).`}
              </p>
              <div className="suggestions">
                {SUGGESTIONS.map((s) => (
                  <button key={s} onClick={() => send(s)} disabled={busy}>
                    {s}
                  </button>
                ))}
              </div>
            </div>
          )}
          {messages.map((m) => (
            <ChatMessage key={m.id} message={m} />
          ))}
          {busy && <div className="msg assistant thinking">Searching documents…</div>}
          <div ref={bottomRef} />
        </section>

        {error && <div className="error">{error}</div>}

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send();
          }}
        >
          <textarea
            value={input}
            placeholder="Ask a question about your documents…"
            rows={2}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button type="submit" disabled={busy || !input.trim()}>
            Send
          </button>
        </form>
      </main>
    </div>
  );
}
