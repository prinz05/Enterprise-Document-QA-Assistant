# Architecture

```
 React chat UI ──► FastAPI (async, JWT auth, SSE streaming) ──► LangGraph agent ──► AWS Bedrock
                       │                                            │              (Claude, Titan embeddings,
                       │                                            │               optional rerank model)
                       │                                            └──► Qdrant (dense + keyword vectors,
                       │                                                         filtered per user)
                       ├──► PostgreSQL (users, documents, conversations, messages; Alembic migrations)
                       ├──► Background ingestion (parse → chunk → embed → index)
                       └──► Langfuse (traces, token usage, eval scores)
```

## Agent workflow (LangGraph)

```
contextualize ─► retrieve ─► [rerank] ─► grade ──(relevant passages)──► generate ─► END
                    ▲                      │
                    │       (none relevant, rewrite budget left)
                    └────── rewrite ◄──────┘
```

| Node | What it does |
|---|---|
| `contextualize` | Rewrites a follow-up ("what about sick leave?") into a standalone query using chat history |
| `retrieve` | Hybrid search over Qdrant, restricted to the user's own and shared documents |
| `rerank` | Optional: scores a larger candidate set (default 20) with a rerank model and keeps the best `k` |
| `grade` | LLM keeps only the passages that help answer the question; an unparseable reply counts as "nothing relevant". With a reranker and `SKIP_GRADING_RERANK_SCORE` set, confident reranker scores replace this model call |
| `rewrite` | If nothing relevant came back, reformulates the query and retries retrieval |
| `generate` | Answers only from the kept passages, citing them as `[1]`, `[2]`; abstains when nothing relevant is found |

Chunks are split on Markdown headings where possible and prefixed with their section title, which is also stored as `section` metadata. DOCX tables are extracted in order, one row per line.

Citations returned by the API are the passages actually referenced in the answer, with source file, page,
chunk index, retrieval score and a snippet.

## Retrieval

- **Hybrid search.** Each chunk is stored with a dense embedding (Titan) and a keyword vector. Keyword
  vectors are BM25-style: saturated term frequency per word, computed locally, with Qdrant's IDF modifier
  weighting rare terms. Qdrant runs both searches and fuses them with Reciprocal Rank Fusion. Vector
  search finds passages with similar meaning; keyword search finds exact terms such as `POL-PRC-031`,
  form numbers or product names that embeddings often miss. Set `RETRIEVAL_MODE=dense` to compare.
- **Reranking.** With `RERANK_PROVIDER=bedrock`, the agent retrieves `RERANK_CANDIDATES` passages and a
  Bedrock rerank model (Amazon Rerank or Cohere Rerank, via its model ARN) re-orders them before grading.
  `lexical` is a keyword-overlap reranker for offline use.
- **Access control.** Every chunk carries its owner and visibility. Searches are filtered in Qdrant, so a
  user's question can only ever retrieve their own documents and documents shared with everyone.

## Documents and ingestion

Uploads return `202 Accepted` immediately. Each file is then parsed (off the event loop), chunked,
embedded and indexed in the background, at most two at a time. Its status goes from `processing` to
`ready` or `failed` with a readable reason, and the UI polls until indexing finishes. If a document is
deleted or re-shared while it is still indexing, the result is reconciled when indexing completes. Uploads
interrupted by a server restart are marked `failed` on startup.

## Project layout

```
backend/
  app/
    main.py            FastAPI app + lifespan wiring
    api/routes.py      REST + streaming endpoints (sign-in, documents, chat)
    api/admin.py       admin endpoints: users, invitations, documents, audit log
    auth.py            password hashing (scrypt) and JWT sign-in
    ratelimit.py       in-process rate limiters (per IP for sign-in, per user for chat and uploads)
    linktokens.py      short single-use tokens for emailed links
    passwords.py       offline check for easy-to-guess passwords
    mailer.py          console / SMTP / no-op email sending
    logging_setup.py   text/JSON logging with a request id per request
    services.py        background ingestion and chat-turn logic
    db.py              SQLAlchemy async models
    observability.py   Langfuse callbacks, token + cost accounting
    rag/
      loader.py        PDF / DOCX / Markdown / text parsing and chunking
      vectorstore.py   Qdrant index: hybrid search, keyword vectors, access filters
      rerank.py        Bedrock and offline rerankers
      llm.py           Bedrock chat + embedding factories (and offline stand-ins)
      graph.py         LangGraph agent
      prompts.py       prompts (version is a hash of their text)
      text.py          tokenizer shared by keyword search and offline mode
  migrations/          Alembic migrations
  loadtest/            load-test script (chat throughput, sign-in storm); see the deployment guide
  eval/
    dataset.jsonl      36 evaluation questions in 5 categories
    run_eval.py        evaluation runner and run-to-run comparison
    generate_dataset.py drafts questions from your own documents for review
    export_feedback.py drafts questions from answers people rated thumbs up / down
  constraints.txt      pinned dependency versions used by the Docker build
  tests/               offline test suite
frontend/              React (Vite) chat interface
  e2e/                 Playwright browser tests (and the screenshot generator)
sample_docs/           five sample company documents used by the eval set
docker-compose.yml     Postgres, Qdrant, backend, frontend
.github/workflows/     CI (tests, lint, frontend, browser tests, Docker builds) and a manual real-model eval
.github/dependabot.yml monthly dependency updates, grouped; risky major versions ignored
```

## Testing

- **Backend** (`pytest`): about 200 offline tests (SQLite, in-memory Qdrant, stub model), plus the migrations on PostgreSQL in CI.
- **Frontend** (`npm test`, Vitest): the streaming parser, formatting, link parsing and a first render of the sign-in and admin dialogs.
- **Browser** (`npm run e2e`, Playwright): the real app in Chromium against a real backend started by `playwright.config.js` on ports 8110 and 5180, with the offline model, an in-memory vector store and a fresh SQLite file per run. The tests share one server, so they run one at a time. `SCREENSHOTS=1 npm run e2e -- screenshots` redraws the pictures in `docs/`. In CI this is the `e2e` job; it is not yet a required check on `main`.

## Database migrations

The schema lives in `backend/migrations` and is applied on startup (`RUN_MIGRATIONS=true`). To change it:

```bash
cd backend
# edit the models in app/db.py, then:
alembic revision --autogenerate -m "describe the change"
# review the generated file in migrations/versions/, then:
alembic upgrade head
```

A test checks that the migrations produce exactly the schema the models describe, on SQLite and (in CI)
on PostgreSQL.

## Observability (Langfuse)

Set `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` (and `LANGFUSE_HOST` if self-hosted). Every chat turn
is traced as one `rag_agent` trace, with a span per graph node and per LLM call, grouped by
conversation (`session_id`) and tagged with the prompt version. Token usage and cost are also stored per
assistant message in PostgreSQL and shown in the UI.

[Back to README](../README.md)

## Operations and security notes

- **Conversation ids are server-generated.** A `conversation_id` that is unknown or belongs to someone else returns `404`; clients cannot choose ids. A conversation is saved only when its first answer completes.
- **Rate limiting** on `/api/auth/*` is in-process (per client IP). Behind several replicas, add a limit at the proxy as well. In the bundled compose setup nginx overwrites `X-Forwarded-For` with the real client address and the backend trusts it (`FORWARDED_ALLOW_IPS`), so each client has its own allowance and spoofed headers are ignored. Only set `FORWARDED_ALLOW_IPS` to trust a proxy that is the sole way to reach the backend; compose publishes port 8000 on `127.0.0.1` only for this reason.
- **Migrations** take a Postgres advisory lock, so replicas starting together run them once. You can also set `RUN_MIGRATIONS=false` and run `alembic upgrade head` as a deploy step.
- **Deleting a document** removes its vectors first. If that fails the document stays listed and the delete can be retried, so chunks are never left searchable without an owner.
- **Uploads** are copied to disk in chunks (`UPLOAD_DIR`) and rejected as soon as they pass `MAX_UPLOAD_MB`, so queued files do not use memory. The spooled file is deleted when indexing finishes, fails or the document is deleted; a restart marks unfinished documents as failed and removes leftover files older than a day.
- **Tokens** are kept in an `HttpOnly` cookie, so injected script cannot read them (see *Cookie sign-in* below). The nginx config also sets a strict Content-Security-Policy. API clients that send their own `Authorization: Bearer` token are unaffected.
- **Prompt injection:** retrieved passages are marked as untrusted evidence in the answer prompt. This reduces, but cannot eliminate, the risk; keep uploads limited to trusted users.
- **Docker:** the backend runs as a non-root user with a health check on `/api/health/ready`; Postgres and Qdrant are published to `127.0.0.1` only; dependency versions are pinned in `backend/constraints.txt` and Qdrant's image is pinned.
- **Scanned PDFs** are read with Tesseract OCR when `OCR_ENABLED=true` (optional install, see Configuration); only pages with no text layer are OCRed.
- **Page breaks:** a document is split as a whole, so a passage running over a page break stays in one chunk and cites the page where it starts.
- **Tracing:** with Langfuse on, chat responses include a `trace_id` to find the run in Langfuse.
- **Types:** `mypy` runs in CI alongside `ruff` and the tests.
- Not covered: a cache for full answers (answers depend on each user's documents, so caching them is easy to get wrong).
- **Usage limits.** Questions and uploads are rate limited per signed-in user, and `DAILY_TOKEN_BUDGET_PER_USER` caps tokens per UTC day (summed from stored answers), so one account cannot run up the model bill. Limits are in-process: with several replicas each one counts separately.
- **Email links.** Verification, reset and invitation links carry a short random token (about 32 characters). Only its hash is stored (`link_tokens` table), it expires, and using it deletes it, so each link works once and a database leak yields no working links. A reset link is also tied to the current password, so changing the password kills it. Forgot-password, resend and sign-up (with verification on) give the same answer for known and unknown addresses, and each address gets at most 3 emails an hour.
- **Admin audit log.** Every admin action is saved in the `audit_log` table in the same transaction as the change, as plain text so it survives deleting the people involved. It never records passwords. Admins read it in the Admin panel.
- **Hashing.** scrypt runs in a small thread pool (4 workers), so sign-ins never freeze the server and a flood of them cannot use every core.
- **Email quota.** Each client may trigger 3 links per address per hour, and an address 10 in total, so a stranger cannot use up someone's quota and block their real reset. Asking for another link does not cancel the first; using any link ends the rest.
- **Invitations.** An admin creates an email-bound, single-use link (`/?invite=…`, `INVITE_EXPIRE_HOURS`). It lets that address register even with `ALLOW_REGISTRATION=false` and skips the domain list. With *Email it to them* ticked the server also mails the link (at most 10 emails an hour to one address); if mail is off or the mail server fails, the link is still shown for the admin to pass on.
- **Password quality.** Where a password is *set* (sign-up, reset, change, admin reset) it must be at least 8 characters and not a common password, a keyboard run such as `abcdefgh`, made of fewer than 4 different characters, or contain the part of the email before the `@`. The check is offline (`app/passwords.py`); nothing about a password leaves the server. Signing in is never checked, so older accounts with weak passwords keep working until their owner changes them.
- **Cookie sign-in.** The web app is signed in by an `HttpOnly`, `SameSite=Lax` cookie (`Secure` when `APP_BASE_URL` is https) that JavaScript cannot read, so injected script cannot steal the token. Cookie requests that change data must also send an `X-Requested-With` header, which another site cannot add. API clients can still send `Authorization: Bearer <token>` (no header needed). Older tokens kept in `localStorage` are removed.
- **Upload checks.** Uploads are checked by content as well as name: PDFs must start like PDFs, `.docx` files must be real zip archives with `word/document.xml`, text files must not be binary. A `.docx` that would unpack to more than 200 MB, more than 200 times its size or more than 5,000 entries, and a PDF over 1,000 pages, is refused.
- **Sessions.** Every sign-in token carries the user's `session_version` (`users.session_version`, migration `0004`). Changing a password, an admin password reset, or **Sign out on all devices** increases the version, so every earlier token is rejected immediately. There is no clock comparison, so back-to-back changes can't be confused. The user changing their own password gets a fresh token and stays signed in. Tokens last `JWT_EXPIRE_MINUTES`.
- **Admins.** `users.is_admin` / `users.is_active` (migration `0002`). Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` to create the first admin at startup; after that, admins can promote others in the **Admin panel** (shown in the sidebar for admins). Admins manage accounts and see document metadata, but cannot read other users' conversations or search their private documents. Every admin action is written to the log with the admin's email. An existing account is promoted at startup only if `ADMIN_PASSWORD` matches its current password (emails are not verified, so this stops a stranger who registered the admin's address first from being promoted). To recover if the only admin forgot their password, set `ADMIN_EMAIL` to an address that has no account yet, together with a new `ADMIN_PASSWORD`, and restart: that admin is created.
