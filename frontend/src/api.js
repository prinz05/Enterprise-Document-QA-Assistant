const BASE = import.meta.env.VITE_API_URL || "";
const TOKEN_KEY = "docqa_token";

let onUnauthorized = () => {};

export const auth = {
  token: () => localStorage.getItem(TOKEN_KEY),
  save: (token) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
  /** Called whenever the API rejects the saved token (expired, or the server's secret changed). */
  onUnauthorized: (handler) => {
    onUnauthorized = handler;
  },
};

function authHeaders(extra = {}) {
  const token = auth.token();
  return token ? { ...extra, Authorization: `Bearer ${token}` } : extra;
}

async function errorFrom(res) {
  if (res.status === 401 && auth.token()) onUnauthorized();
  let detail = res.statusText;
  try {
    detail = (await res.json()).detail || detail;
  } catch {
    /* not JSON */
  }
  if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; "); // FastAPI validation errors
  return new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
}

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, { ...options, headers: authHeaders(options.headers) });
  if (!res.ok) throw await errorFrom(res);
  return res.status === 204 ? null : res.json();
}

const json = (method, body) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/**
 * POST a question to the streaming endpoint and call onEvent for each Server-Sent Event:
 * conversation, status, token, done or error. Resolves when the stream ends.
 */
async function chatStream(question, conversationId, onEvent, signal) {
  const res = await fetch(`${BASE}/api/chat/stream`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json", Accept: "text/event-stream" }),
    body: JSON.stringify({ question, conversation_id: conversationId }),
    signal,
  });
  if (!res.ok || !res.body) throw await errorFrom(res);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      const data = block
        .split("\n")
        .filter((line) => line.startsWith("data: "))
        .map((line) => line.slice(6))
        .join("\n");
      if (data) onEvent(JSON.parse(data));
    }
  }
}

export const api = {
  register: (email, password) => request("/api/auth/register", json("POST", { email, password })),
  login: (email, password) => request("/api/auth/login", json("POST", { email, password })),
  me: () => request("/api/auth/me"),

  chatStream,
  listDocuments: () => request("/api/documents"),
  uploadDocuments: (files, visibility) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    form.append("visibility", visibility);
    return request("/api/documents", { method: "POST", body: form });
  },
  setVisibility: (id, visibility) => request(`/api/documents/${id}`, json("PATCH", { visibility })),
  deleteDocument: (id) => request(`/api/documents/${id}`, { method: "DELETE" }),
  listConversations: () => request("/api/conversations"),
  getMessages: (id) => request(`/api/conversations/${id}/messages`),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: "DELETE" }),
};
