import { createSseParser } from "./sse.js";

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
  const parser = createSseParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const event of parser.push(decoder.decode(value, { stream: true }))) onEvent(event);
  }
}

export const api = {
  publicConfig: () => request("/api/config"),
  register: (email, password, invite_token) =>
    request("/api/auth/register", json("POST", { email, password, ...(invite_token ? { invite_token } : {}) })),
  inviteDetails: (token) => request(`/api/auth/invite?token=${encodeURIComponent(token)}`),
  verifyEmail: (token) => request("/api/auth/verify-email", json("POST", { token })),
  resendVerification: (email) => request("/api/auth/resend-verification", json("POST", { email })),
  forgotPassword: (email) => request("/api/auth/forgot-password", json("POST", { email })),
  resetPassword: (token, new_password) => request("/api/auth/reset-password", json("POST", { token, new_password })),
  adminInvite: (email) => request("/api/admin/invites", json("POST", { email })),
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
  changePassword: (current_password, new_password) =>
    request("/api/auth/change-password", json("POST", { current_password, new_password })),
  logoutAll: () => request("/api/auth/logout-all", { method: "POST" }),
  adminAudit: () => request("/api/admin/audit?limit=50"),
  adminStats: () => request("/api/admin/stats"),
  adminUsers: () => request("/api/admin/users"),
  adminUpdateUser: (id, changes) => request(`/api/admin/users/${id}`, json("PATCH", changes)),
  adminResetPassword: (id, password) => request(`/api/admin/users/${id}/reset-password`, json("POST", { password })),
  adminDeleteUser: (id) => request(`/api/admin/users/${id}`, { method: "DELETE" }),
  adminDocuments: () => request("/api/admin/documents"),
  adminDeleteDocument: (id) => request(`/api/admin/documents/${id}`, { method: "DELETE" }),
  listConversations: () => request("/api/conversations"),
  getMessages: (id) => request(`/api/conversations/${id}/messages`),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: "DELETE" }),
};
