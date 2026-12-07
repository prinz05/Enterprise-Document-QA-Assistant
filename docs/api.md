# API

Endpoints under `/api/admin` need an admin account (`403` otherwise). All endpoints except `/api/health`, `/api/health/ready` and the sign-in endpoints need an `Authorization: Bearer <token>` header.

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/auth/register` | `{email, password}` → token and user (can be disabled with `ALLOW_REGISTRATION=false`). Passwords must be 8+ characters and not easy to guess, otherwise `422` with the reason |
| `GET` | `/api/config` | Public: `{app_name, allow_registration}` for the sign-in screen |
| `GET` | `/api/auth/invite?token=` | The address an invitation is for (`404` if invalid or expired) |
| `POST` | `/api/auth/verify-email` | `{token}` from the emailed link: confirms the address, returns a sign-in token |
| `POST` | `/api/auth/resend-verification` | `{email}`: always `202` |
| `POST` | `/api/auth/forgot-password` | `{email}`: always `202`, emails a one-time reset link only if the account exists |
| `POST` | `/api/auth/reset-password` | `{token, new_password}`: link works once, ends other sign-ins, returns a sign-in token |
| `POST` | `/api/auth/login` | `{email, password}` → token and user |
| `POST` | `/api/auth/logout` | Forget the sign-in cookie on this device (`204`) |
| `GET` | `/api/auth/me` | The signed-in user |
| `GET` | `/api/suggestions` | Example questions for an empty chat (`SUGGESTED_QUESTIONS`; may be empty) |
| `POST` | `/api/auth/logout-all` | Ends every sign-in of your account, including this one (`204`) |
| `POST` | `/api/auth/change-password` | `{current_password, new_password}` → a fresh token. Ends all other sign-ins; a wrong current password is `400` |
| `POST` | `/api/documents` | Upload files (`multipart/form-data`: `files`, optional `visibility=private\|shared`); returns `202` and indexes in the background |
| `GET` | `/api/documents` | Your documents (any status) plus documents others have shared |
| `PATCH` | `/api/documents/{id}` | `{visibility}`: share or unshare your document |
| `DELETE` | `/api/documents/{id}` | Remove your document and its vectors |
| `POST` | `/api/chat/stream` | `{question, conversation_id?}` streamed as Server-Sent Events (used by the UI) |
| `POST` | `/api/chat` | Same request → answer, citations, latency, tokens, cost |
| `GET` | `/api/conversations` | Your conversations (`limit` ≤ 200, `offset`) |
| `GET` | `/api/conversations/{id}/messages` | Conversation history (`limit` ≤ 1000, `offset`) |
| `DELETE` | `/api/conversations/{id}` | Delete a conversation |
| `PUT` | `/api/messages/{id}/feedback` | Rate one of your own answers: `{"rating": "up"}`, `"down"`, or `null` to take it back |
| `GET` | `/api/health` | Health and config |
| `GET` | `/api/health/ready` | Readiness probe: `200` only if Postgres and Qdrant respond, otherwise `503` |

## Streaming

`POST /api/chat/stream` runs the same LangGraph agent through `astream_events` and sends Server-Sent Events:

| Event | Payload | When |
|---|---|---|
| `conversation` | `conversation_id` | Immediately |
| `status` | `step`, `label` (e.g. `retrieve`, "Searching documents") | As each graph node starts |
| `token` | `text` | Each chunk of the answer from the `generate` node |
| `done` | Same fields as `POST /api/chat`, including `trace_id` (the Langfuse trace, `null` when tracing is off) | After the turn is saved |
| `error` | `detail` | If the turn fails (no partial turn is saved) |

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login -H "Content-Type: application/json" \
  -d '{"email": "you@example.com", "password": "your-password"}' | jq -r .access_token)
curl -N -X POST localhost:8000/api/chat/stream \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"question": "How many PTO days can I carry over?"}'
```

The chat UI shows each step while the agent searches, renders the answer as it streams, and has a
Stop button that cancels the request.

[Back to README](../README.md)

## Admin endpoints

Require an admin; the admin flag is re-checked on every request, so revoking it takes effect immediately.
Admins see account and document **metadata** only: never other users' conversations or document text.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/admin/stats` | User, document, conversation and message counts; total tokens and cost; how many answers were rated good and bad |
| `GET` | `/api/admin/users` | All users with document and conversation counts (`limit` ≤ 500, `offset`) |
| `PATCH` | `/api/admin/users/{id}` | `{is_active?, is_admin?}`: disable/enable an account, grant/revoke admin |
| `GET` | `/api/admin/audit` | What admins did (invites, disables, role changes, password resets, deletions), newest first |
| `POST` | `/api/admin/invites` | `{email, send_email?}` → `{link, expires_in_hours, emailed}`: a sign-up link for that address, valid even when registration is closed. With `send_email` it is also mailed; `emailed` says whether that worked, and the link is returned either way |
| `POST` | `/api/admin/users/{id}/reset-password` | `{password}`: set a new password (same rules as sign-up) |
| `DELETE` | `/api/admin/users/{id}` | Delete the account with its documents, vectors and conversations |
| `GET` | `/api/admin/documents` | Every document's metadata, with owner |
| `DELETE` | `/api/admin/documents/{id}` | Delete any document and its vectors |

An admin cannot disable, demote or delete their own account, so there is always at least one admin.
A disabled user gets `403` at sign-in, and their existing tokens stop working at once (`401`).
