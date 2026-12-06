# Enterprise Document Q&A Assistant (RAG)

A retrieval-augmented assistant that answers questions over internal documents **with cited sources**.
Documents are chunked, embedded and indexed in **Qdrant** for **hybrid (vector + keyword) search**; a
multi-step **LangGraph** agent running on **AWS Bedrock** retrieves, optionally **reranks**, grades and
answers; **FastAPI** serves it asynchronously with **streaming** responses; **PostgreSQL** (with
**Alembic** migrations) stores users, documents and conversation history; and a **React** chat UI shows
answers with expandable source passages. Users sign in, and each document is **private or shared**, so
people only get answers from documents they are allowed to see. **Langfuse** tracing and an
**evaluation set** track answer quality, latency and cost across prompt and retrieval changes.

**Stack:** Python · FastAPI · LangChain · LangGraph · AWS Bedrock · Qdrant · PostgreSQL · Alembic · Langfuse · React

> **This README is the overview.** For how the project works in full, read the documentation in
> [`docs/`](docs/): [Architecture](docs/architecture.md) · [API](docs/api.md) ·
> [Evaluation](docs/evaluation.md) · [Configuration](docs/configuration.md).

![Chat interface showing a cited answer, and the document list with private, shared and failed uploads](docs/screenshot.png)

<sub>Screenshot taken in offline demo mode (`LLM_PROVIDER=fake`): answers are the best-matching sentence from
the retrieved passage, and token/cost counters read 0 because no model is called. With Bedrock, Claude writes
the answers.</sub>

## Features

- **Cited answers.** Every answer cites the passages it used, with file, page and a snippet.
- **Hybrid search.** Vector and keyword search fused with Reciprocal Rank Fusion, with optional Bedrock reranking.
- **Multi-step agent.** LangGraph rewrites follow-ups, grades passages, retries weak queries and abstains when nothing relevant is found.
- **Per-user access.** Sign-in with JWT; documents are private or shared, and searches are filtered per user in Qdrant.
- **Background ingestion.** PDF, DOCX, Markdown and text are parsed, chunked, embedded and indexed after upload, with live status. Scanned PDFs can be read with optional OCR (`OCR_ENABLED`, see [Configuration](docs/configuration.md)).
- **Streaming.** Answers stream over Server-Sent Events, with each agent step shown as it runs.
- **Usage limits and invitations.** Per-user rate limits and a daily token budget protect your model bill; sign-up can be open, limited to your email domains, or invitation-only.
- **Email verification and password reset.** Optional verified sign-up, forgot-password links, and no way to probe which emails have accounts. Set `MAIL_PROVIDER=smtp` to send real mail.
- **Admin panel.** Create the first admin with `ADMIN_EMAIL` / `ADMIN_PASSWORD`; admins manage users (disable, promote, reset password, delete) and documents without seeing anyone's chats.
- **Hardened by default.** Login rate limiting, server-generated conversation ids, chunked upload limits, security headers, a non-root container, readiness checks and request-id logging. See [Operations and security notes](docs/architecture.md#operations-and-security-notes).
- **Measured quality.** Langfuse tracing and a 36-question eval set track accuracy, latency and cost across changes.

## Architecture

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

See [Architecture](docs/architecture.md) for the agent workflow, retrieval and ingestion details.

## Quick start (Docker)

1. Enable a Claude model and `amazon.titan-embed-text-v2:0` in the AWS Bedrock console for your region.
2. Configure:
   ```bash
   cp .env.example .env
   # set AWS credentials / region, BEDROCK_CHAT_MODEL_ID, JWT_SECRET, and optionally the Langfuse keys
   ```
3. Run:
   ```bash
   docker compose up --build
   ```
4. Open http://localhost:3000, create an account, upload documents from `sample_docs/` (or your own), and
   ask questions. API docs: http://localhost:8000/docs

Postgres and Qdrant are published on `127.0.0.1` only. The backend reports readiness at `/api/health/ready`, and `docker compose` waits for it before starting the frontend.

The backend applies database migrations on startup. If you ran an earlier version of this project, reset
its data once with `docker compose down -v`: earlier versions created tables without Alembic and stored
vectors without keyword vectors.

> No AWS account? Set `LLM_PROVIDER=fake` to run the full pipeline offline with a deterministic
> stand-in model and embeddings.

## Local development

```bash
# infrastructure
docker compose up -d postgres qdrant

# backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp ../.env.example .env
uvicorn app.main:app --reload

# frontend (new terminal)
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to :8000
```

Database migrations are applied on startup; see [Architecture](docs/architecture.md#database-migrations) to change the schema.

## Tests

```bash
cd backend
pytest --cov=app    # coverage report; plain `pytest` also works
# also test migrations on PostgreSQL:
TEST_POSTGRES_URL=postgresql+asyncpg://rag:rag@localhost:5432/rag_test pytest tests/test_migrations.py
```

The tests run fully offline: keyword-hashing embeddings, an in-memory Qdrant, SQLite and a stub model that
answers with the best-matching source sentence. They cover auth, access control between users, background
ingestion, hybrid search, reranking, streaming, migrations and the consistency of the eval dataset. CI also
runs the migration tests against PostgreSQL.

Frontend tests (Vitest) cover the streaming parser:

```bash
cd frontend
npm test
```

Type checking and linting run in CI (`mypy`, `ruff`).

A nightly workflow (`.github/workflows/eval.yml`) runs the eval set against real Bedrock; it needs
`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` repository secrets.

## Documentation

| Page | Contents |
|---|---|
| [Architecture](docs/architecture.md) | Agent workflow, retrieval, ingestion, project layout, migrations, observability |
| [API](docs/api.md) | Endpoints, authentication, streaming events |
| [Evaluation](docs/evaluation.md) | Eval set, metrics, results, building an eval set from your own documents |
| [Configuration](docs/configuration.md) | All environment variables |
