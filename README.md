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

![Chat interface showing a cited answer, and the document list with private, shared and failed uploads](docs/screenshot.png)

<sub>Screenshot taken in offline demo mode (`LLM_PROVIDER=fake`): answers are the best-matching sentence from
the retrieved passage, and token/cost counters read 0 because no model is called. With Bedrock, Claude writes
the answers.</sub>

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

### Agent workflow (LangGraph)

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
| `grade` | LLM keeps only the passages that help answer the question |
| `rewrite` | If nothing relevant came back, reformulates the query and retries retrieval |
| `generate` | Answers only from the kept passages, citing them as `[1]`, `[2]`; abstains when nothing relevant is found |

Citations returned by the API are the passages actually referenced in the answer, with source file, page,
chunk index, retrieval score and a snippet.

### Retrieval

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

### Documents and ingestion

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
    api/routes.py      REST + streaming endpoints
    auth.py            password hashing (scrypt) and JWT sign-in
    services.py        background ingestion and chat-turn logic
    db.py              SQLAlchemy async models
    observability.py   Langfuse callbacks, token + cost accounting
    rag/
      loader.py        PDF / DOCX / Markdown / text parsing and chunking
      vectorstore.py   Qdrant index: hybrid search, keyword vectors, access filters
      rerank.py        Bedrock and offline rerankers
      llm.py           Bedrock chat + embedding factories (and offline stand-ins)
      graph.py         LangGraph agent
      prompts.py       versioned prompts
      text.py          tokenizer shared by keyword search and offline mode
  migrations/          Alembic migrations
  eval/
    dataset.jsonl      36 evaluation questions in 5 categories
    run_eval.py        evaluation runner and run-to-run comparison
    generate_dataset.py drafts questions from your own documents for review
  tests/               offline test suite
frontend/              React (Vite) chat interface
sample_docs/           five sample company documents used by the eval set
docker-compose.yml     Postgres, Qdrant, backend, frontend
```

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

### Database migrations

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

## API

All endpoints except `/api/health` and the sign-in endpoints need an `Authorization: Bearer <token>` header.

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
| `GET` | `/api/conversations` | Your conversations |
| `GET` | `/api/conversations/{id}/messages` | Conversation history |
| `DELETE` | `/api/conversations/{id}` | Delete a conversation |
| `GET` | `/api/health` | Health and config |

### Streaming

`POST /api/chat/stream` runs the same LangGraph agent through `astream_events` and sends Server-Sent Events:

| Event | Payload | When |
|---|---|---|
| `conversation` | `conversation_id` | Immediately |
| `status` | `step`, `label` (e.g. `retrieve`, "Searching documents") | As each graph node starts |
| `token` | `text` | Each chunk of the answer from the `generate` node |
| `done` | Same fields as `POST /api/chat` | After the turn is saved |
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

## Observability (Langfuse)

Set `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` (and `LANGFUSE_HOST` if self-hosted). Every chat turn
is traced as one `rag_agent` trace, with a span per graph node and per LLM call, grouped by
conversation (`session_id`) and tagged with the prompt version. Token usage and cost are also stored per
assistant message in PostgreSQL and shown in the UI.

## Evaluation

`backend/eval/dataset.jsonl` holds 36 questions over the five documents in `sample_docs/`, each with
expected source documents, must-include facts and a reference answer:

| Category | Count | Tests |
|---|---|---|
| `factual` | 21 | Single facts: limits, deadlines, approvals |
| `identifier` | 5 | Questions naming an exact ID such as `POL-PRC-031` or `SEC-VR-12` (where keyword search matters) |
| `multi_doc` | 3 | Answers that need passages from two documents |
| `follow_up` | 3 | Follow-ups that only make sense with the earlier turns (`history`) |
| `out_of_scope` | 4 | Questions the documents don't answer, which the assistant should decline |

```bash
cd backend
python -m eval.run_eval --label baseline
# change a prompt, chunking or retrieval setting, then compare:
python -m eval.run_eval --label dense --retrieval-mode dense --compare baseline
python -m eval.run_eval --label reranked --rerank bedrock --compare baseline
python -m eval.run_eval --label k4 --k 4 --compare baseline
python -m eval.run_eval --label chunks500 --chunk-size 500 --compare baseline
```

Results are saved to `eval/results/<label>.json`, with a breakdown per category. With Langfuse enabled,
every eval question is traced and its scores are attached to the trace so runs can be compared in the
Langfuse UI.

### Building an eval set from your own documents

The sample questions cover the sample documents. To evaluate on your own documents, draft questions with
the model and review them:

```bash
cd backend
python -m eval.generate_dataset --docs /path/to/your/docs --n 40 --out eval/generated.jsonl
```

Each draft records the passage it came from and is marked `"reviewed": false`. Read each one, fix or
delete it, set `"reviewed": true`, and add it to your dataset. `run_eval` skips unreviewed items unless you
pass `--include-unreviewed`, so model-written questions never count without a human check.

### Metrics

| Metric | What it measures |
|---|---|
| Retrieval hit rate | A passage from an expected source document survived relevance grading |
| Source recall | Share of the expected source documents that survived (matters for multi-document questions) |
| Citation precision | Share of cited passages that come from an expected source |
| Keyword recall | Share of must-include facts (e.g. "14", "2 weeks") present in the answer |
| Abstention accuracy | Out-of-scope questions answered with "not found" and no citations |
| Judge faithfulness / correctness | LLM-as-judge scores (1–5): claims supported by context; matches the reference |
| Latency p50 / p95 | End-to-end agent time per question |
| Avg tokens / cost | Tokens across all graph steps, priced with `PRICE_*_PER_MTOK` |

### Results

Bedrock results are pending: they will be added after the first run against AWS Bedrock with the
36-question sample set.

| Run | Model | Retrieval | Rerank | Hit rate | Source recall | Keyword recall | Abstention | Faithfulness | Correctness | p50 latency | Avg cost |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | Claude Opus 5.5 (Bedrock) | hybrid | none | — | — | — | — | — | — | — | — |
| dense | Claude Opus 5.5 (Bedrock) | dense | none | — | — | — | — | — | — | — | — |
| reranked | Claude Opus 5.5 (Bedrock) | hybrid | Bedrock | — | — | — | — | — | — | — | — |

Offline mode (`LLM_PROVIDER=fake`) also runs the eval end to end and is used as a smoke test in CI, but
its scores reflect keyword matching and a stub judge, not model quality, so they are not reported here.

## Tests

```bash
cd backend
pytest
# also test migrations on PostgreSQL:
TEST_POSTGRES_URL=postgresql+asyncpg://rag:rag@localhost:5432/rag_test pytest tests/test_migrations.py
```

The tests run fully offline: keyword-hashing embeddings, an in-memory Qdrant, SQLite and a stub model that
answers with the best-matching source sentence. They cover auth, access control between users, background
ingestion, hybrid search, reranking, streaming, migrations and the consistency of the eval dataset. CI also
runs the migration tests against PostgreSQL.

## Configuration

All settings are environment variables; see [`.env.example`](.env.example). Key ones:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `bedrock` | `bedrock` or `fake` (offline) |
| `AWS_REGION` | `us-east-1` | Bedrock region |
| `BEDROCK_CHAT_MODEL_ID` | `us.anthropic.claude-opus-5-5` | Answering model |
| `BEDROCK_GRADER_MODEL_ID` | chat model | Grading / rewriting / judging model |
| `BEDROCK_EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` | Embedding model |
| `EMBEDDING_DIM` | `1024` | Embedding size; must match the embedding model |
| `QDRANT_URL` | `http://localhost:6333` | Qdrant server |
| `QDRANT_COLLECTION` | `enterprise_docs` | Qdrant collection for document chunks |
| `DATABASE_URL` | `postgresql+asyncpg://rag:rag@localhost:5432/rag` | PostgreSQL connection (async driver) |
| `JWT_SECRET` | random per start | Signs login tokens; set a long random value in production |
| `ALLOW_REGISTRATION` | `true` | Allow new accounts to sign up |
| `RETRIEVAL_MODE` | `hybrid` | `hybrid` (vector + keyword) or `dense` |
| `RERANK_PROVIDER` | `none` | `none`, `bedrock` (needs `BEDROCK_RERANK_MODEL_ARN`) or `lexical` |
| `RERANK_CANDIDATES` | `20` | Passages retrieved for reranking |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `150` | Chunking |
| `RETRIEVAL_K` | `6` | Passages passed on to grading per query |
| `MAX_QUERY_REWRITES` | `1` | Retries with a reformulated query |
| `RUN_MIGRATIONS` | `true` | Apply Alembic migrations on startup |
| `PRICE_INPUT_PER_MTOK` / `PRICE_OUTPUT_PER_MTOK` | `4` / `20` | Cost tracking (USD per 1M tokens) |
