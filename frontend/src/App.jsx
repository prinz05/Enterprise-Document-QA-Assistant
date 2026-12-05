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
  const abortRef = useRef(null);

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

    const pendingId = `pending-${Date.now()}`;
    const update = (patch) =>
      setMessages((list) => list.map((m) => (m.id === pendingId ? { ...m, ...patch(m) } : m)));
    setMessages((m) => [
      ...m,
      { id: `user-${Date.now()}`, role: "user", content: text },
      { id: pendingId, role: "assistant", content: "", streaming: true, status: "Starting" },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    let finished = false;
    try {
      await api.chatStream(
        text,
        activeId,
        (event) => {
          if (event.type === "conversation") {
            setActiveId(event.conversation_id);
          } else if (event.type === "status") {
            update(() => ({ status: event.label }));
          } else if (event.type === "token") {
            update((m) => ({ content: m.content + event.text }));
          } else if (event.type === "done") {
            finished = true;
            update(() => ({
              id: event.message_id,
              content: event.answer,
              streaming: false,
              citations: event.citations,
              latency_ms: event.latency_ms,
              input_tokens: event.usage.input_tokens,
              output_tokens: event.usage.output_tokens,
              cost_usd: event.usage.cost_usd,
              rewritten_query: event.rewritten_query,
            }));
          } else if (event.type === "error") {
            throw new Error(event.detail);
          }
        },
        controller.signal
      );
      if (!finished) throw new Error("The connection closed before the answer finished.");
      refresh();
    } catch (e) {
      // Drop the unfinished answer: the server only saves complete turns.
      setMessages((list) => list.filter((m) => m.id !== pendingId));
      if (e.name !== "AbortError") setError(e.message);
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  }

  function stop() {
    abortRef.current?.abort();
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
          {busy ? (
            <button type="button" className="stop" onClick={stop}>
              Stop
            </button>
          ) : (
            <button type="submit" disabled={!input.trim()}>
              Send
            </button>
          )}
        </form>
      </main>
    </div>
  );
}
