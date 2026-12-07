import { useCallback, useEffect, useRef, useState } from "react";
import { api, auth } from "./api.js";
import AdminPanel from "./components/AdminPanel.jsx";
import ChangePasswordDialog from "./components/ChangePasswordDialog.jsx";
import AuthScreen from "./components/AuthScreen.jsx";
import ChatMessage from "./components/ChatMessage.jsx";
import Sidebar from "./components/Sidebar.jsx";
import ThemeToggle from "./components/ThemeToggle.jsx";
import { isNearBottom } from "./scroll.js";

export default function App() {
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(auth.hint());

  const signOut = useCallback(() => {
    auth.clear();
    setUser(null);
    api.logout().catch(() => {}); // asks the server to forget the cookie on this device
  }, []);

  useEffect(() => {
    auth.onUnauthorized(signOut);
    if (!auth.hint()) return;
    api
      .me()
      .then(setUser)
      .catch(signOut)
      .finally(() => setChecking(false));
  }, [signOut]);

  if (checking) return <div className="auth muted">Loading…</div>;
  if (!user) {
    return (
      <AuthScreen
        onSignedIn={(_token, signedIn) => {
          auth.markSignedIn(); // the server already set the HttpOnly cookie; the token itself is not kept
          setUser(signedIn);
        }}
      />
    );
  }
  // key: a different user gets a fresh workspace with no leftover state.
  return <Workspace key={user.id} user={user} onSignOut={signOut} />;
}

function Workspace({ user, onSignOut }) {
  const [conversations, setConversations] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [view, setView] = useState("chat"); // "chat" | "admin"
  const [changingPassword, setChangingPassword] = useState(false);
  const [suggestions, setSuggestions] = useState([]);
  const [unanswered, setUnanswered] = useState(null); // {id, text} of a question that got no answer
  const messagesRef = useRef(null);
  const followRef = useRef(true); // keep the newest text in view until the reader scrolls up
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
    api
      .suggestions()
      .then(setSuggestions)
      .catch(() => {}); // optional: the chat works without them
  }, []);

  // Uploads are indexed in the background: poll until none is still processing, backing off from 2 s to 10 s.
  const processing = documents.some((d) => d.status === "processing");
  useEffect(() => {
    if (!processing) return undefined;
    let delay = 2000;
    let timer;
    let cancelled = false;
    const poll = async () => {
      try {
        const docs = await api.listDocuments();
        if (!cancelled) setDocuments(docs);
      } catch {
        /* keep polling */
      }
      delay = Math.min(delay * 1.5, 10000);
      if (!cancelled) timer = setTimeout(poll, delay);
    };
    timer = setTimeout(poll, delay);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [processing]);

  useEffect(() => {
    const box = messagesRef.current;
    if (box && followRef.current) box.scrollTop = box.scrollHeight;
  }, [messages, busy]);

  async function openConversation(id) {
    followRef.current = true;
    setActiveId(id);
    setError("");
    setUnanswered(null);
    try {
      setMessages(await api.getMessages(id));
    } catch (e) {
      setError(e.message);
    }
  }

  function newConversation() {
    followRef.current = true;
    setActiveId(null);
    setMessages([]);
    setError("");
    setUnanswered(null);
  }

  async function deleteConversation(id) {
    try {
      await api.deleteConversation(id);
    } catch (e) {
      setError(e.message);
    }
    if (id === activeId) newConversation();
    refresh();
  }

  async function send(question) {
    const text = (question ?? input).trim();
    if (!text || busy) return;
    setInput("");
    setError("");
    setUnanswered(null);
    setBusy(true);
    followRef.current = true; // a new question always jumps to the bottom

    const userId = `user-${Date.now()}`;
    const pendingId = `pending-${Date.now()}`;
    const update = (patch) => setMessages((list) => list.map((m) => (m.id === pendingId ? { ...m, ...patch(m) } : m)));
    setMessages((m) => [
      ...m,
      { id: userId, role: "user", content: text },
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
          if (event.type === "status") {
            update(() => ({ status: event.label }));
          } else if (event.type === "token") {
            update((m) => ({ content: m.content + event.text }));
          } else if (event.type === "done") {
            finished = true;
            // The server only stores complete turns, so the conversation exists from here on.
            setActiveId(event.conversation_id);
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
        controller.signal,
      );
      if (!finished) throw new Error("The connection closed before the answer finished.");
      refresh();
    } catch (e) {
      // Drop the unfinished answer: the server only saves complete turns.
      setMessages((list) => list.filter((m) => m.id !== pendingId));
      setUnanswered({ id: userId, text });
      if (e.name !== "AbortError") setError(e.message);
    } finally {
      abortRef.current = null;
      setBusy(false);
    }
  }

  function retry() {
    setMessages((list) => list.filter((m) => m.id !== unanswered.id)); // send() adds the question again
    send(unanswered.text);
  }

  function stop() {
    abortRef.current?.abort();
  }

  async function upload(files, visibility) {
    setError("");
    try {
      await api.uploadDocuments(files, visibility);
      refresh();
    } catch (e) {
      setError(`Upload failed: ${e.message}`);
    }
  }

  async function documentAction(action) {
    setError("");
    try {
      await action();
    } catch (e) {
      setError(e.message);
    }
    refresh();
  }

  const readyCount = documents.filter((d) => d.status === "ready").length;
  // Only offered while the unanswered question is on screen (the reader may have switched conversations).
  const canRetry = !busy && messages.some((m) => m.id === unanswered?.id);

  return (
    <div className="layout">
      <Sidebar
        user={user}
        conversations={conversations}
        documents={documents}
        activeId={activeId}
        onSelect={openConversation}
        onNew={newConversation}
        onDeleteConversation={deleteConversation}
        onUpload={upload}
        onDeleteDocument={(id) => documentAction(() => api.deleteDocument(id))}
        onSetVisibility={(id, v) => documentAction(() => api.setVisibility(id, v))}
        onSignOut={onSignOut}
        onOpenAdmin={() => setView("admin")}
        onChangePassword={() => setChangingPassword(true)}
      />
      {view === "admin" && user.is_admin ? (
        <AdminPanel currentUser={user} onClose={() => setView("chat")} />
      ) : (
        <main className="chat">
          <header className="chat-header">
            <h1>Enterprise Document Q&amp;A</h1>
            <span className="muted">Answers grounded in your documents, with citations</span>
            <ThemeToggle className="push-right" />
          </header>

          <section
            className="messages"
            aria-live="polite"
            aria-busy={busy}
            ref={messagesRef}
            onScroll={(e) => {
              followRef.current = isNearBottom(e.currentTarget);
            }}
          >
            {messages.length === 0 && (
              <div className="empty">
                <p>
                  {readyCount === 0
                    ? "Upload PDF, DOCX, Markdown or text files in the sidebar, then ask a question."
                    : `Ask anything about the ${readyCount} document(s) you can access.`}
                </p>
                <div className="suggestions">
                  {suggestions.map((s) => (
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
            {canRetry && (
              <div className="retry muted">
                No answer to this question.
                <button type="button" className="tiny" onClick={retry}>
                  Retry
                </button>
              </div>
            )}
          </section>

          {error && (
            <div className="error" role="alert">
              {error}
            </div>
          )}

          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              send();
            }}
          >
            <textarea
              aria-label="Your question"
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
      )}
      {changingPassword && (
        <ChangePasswordDialog
          onClose={() => setChangingPassword(false)}
          onSignOutEverywhere={async () => {
            try {
              await api.logoutAll();
            } finally {
              onSignOut();
            }
          }}
        />
      )}
    </div>
  );
}
