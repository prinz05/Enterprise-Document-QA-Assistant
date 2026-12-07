import { createSseParser } from "./sse.js";

const BASE = import.meta.env.VITE_API_URL || "";
const HINT_KEY = "docqa_signed_in";

let onUnauthorized = () => {};

// The sign-in token lives in an HttpOnly cookie that JavaScript cannot read, so a script injected into the page
// cannot steal it. All we keep is a harmless flag saying "ask the server who I am" so visitors don't trigger a
// pointless request.
if (typeof localStorage !== "undefined") localStorage.removeItem("docqa_token"); // older versions kept the token here

export const auth = {
  hint: () => localStorage.getItem(HINT_KEY) === "1",
  markSignedIn: () => localStorage.setItem(HINT_KEY, "1"),
  clear: () => localStorage.removeItem(HINT_KEY),
  /** Called whenever the API says the sign-in is no longer valid (expired, signed out elsewhere, disabled). */
  onUnauthorized: (handler) => {
    onUnauthorized = handler;
  },
};

// The server requires this header on cookie-authenticated writes; a page on another site cannot add it.
function authHeaders(extra = {}) {
  return { "X-Requested-With": "docqa", ...extra };
}

const credentials = BASE ? "include" : "same-origin";

async function errorFrom(res) {
  if (res.status === 401 && auth.hint()) onUnauthorized();
  let detail = res.statusText;
  try {
    detail = (await res.json()).detail || detail;
  } catch {
    /* not JSON */
  }
  if (Array.isArray(detail)) detail = detail.map((d) => String(d.msg).replace(/^Value error, /, "")).join("; "); // FastAPI validation errors
  return new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
}

async function request(path, options = {}) {
  const res = await fetch(`${BASE}${path}`, { ...options, credentials, headers: authHeaders(options.headers) });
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
    credentials,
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
  suggestions: () => request("/api/suggestions"),
  register: (email, password, invite_token) =>
    request("/api/auth/register", json("POST", { email, password, ...(invite_token ? { invite_token } : {}) })),
  inviteDetails: (token) => request(`/api/auth/invite?token=${encodeURIComponent(token)}`),
  verifyEmail: (token) => request("/api/auth/verify-email", json("POST", { token })),
  resendVerification: (email) => request("/api/auth/resend-verification", json("POST", { email })),
  forgotPassword: (email) => request("/api/auth/forgot-password", json("POST", { email })),
  resetPassword: (token, new_password) => request("/api/auth/reset-password", json("POST", { token, new_password })),
  adminInvite: (email, send_email = false) => request("/api/admin/invites", json("POST", { email, send_email })),
  login: (email, password) => request("/api/auth/login", json("POST", { email, password })),
  me: () => request("/api/auth/me"),
  logout: () => request("/api/auth/logout", { method: "POST" }),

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
  rateAnswer: (messageId, rating) => request(`/api/messages/${messageId}/feedback`, json("PUT", { rating })),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: "DELETE" }),
};
