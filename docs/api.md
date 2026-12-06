# API

All endpoints except `/api/health`, `/api/health/ready` and the sign-in endpoints need an `Authorization: Bearer <token>` header.

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/auth/register` | `{email, password}` → token and user (can be disabled with `ALLOW_REGISTRATION=false`) |
| `POST` | `/api/auth/login` | `{email, password}` → token and user |
| `GET` | `/api/auth/me` | The signed-in user |
| `POST` | `/api/documents` | Upload files (`multipart/form-data`: `files`, optional `visibility=private\|shared`); returns `202` and indexes in the background |
| `GET` | `/api/documents` | Your documents (any status) plus documents others have shared |
| `PATCH` | `/api/documents/{id}` | `{visibility}`: share or unshare your document |
| `DELETE` | `/api/documents/{id}` | Remove your document and its vectors |
| `POST` | `/api/chat/stream` | `{question, conversation_id?}` streamed as Server-Sent Events (used by the UI) |
| `POST` | `/api/chat` | Same request → answer, citations, latency, tokens, cost |
| `GET` | `/api/conversations` | Your conversations (`limit` ≤ 200, `offset`) |
| `GET` | `/api/conversations/{id}/messages` | Conversation history (`limit` ≤ 1000, `offset`) |
| `DELETE` | `/api/conversations/{id}` | Delete a conversation |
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
