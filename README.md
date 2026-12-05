# Enterprise Document Q&A Assistant (RAG)

A retrieval-augmented assistant that answers questions over internal documents **with cited sources**.
Documents are chunked, embedded and indexed in **Qdrant**; a multi-step **LangGraph** agent running on
**AWS Bedrock** retrieves, grades and answers; **FastAPI** serves it asynchronously, **PostgreSQL**
stores conversation history, and a **React** chat UI shows answers with expandable source passages.
**Langfuse** tracing and an **evaluation set** track answer quality, latency and cost across prompt and
retrieval changes.

**Stack:** Python · FastAPI · LangChain · LangGraph · AWS Bedrock · Qdrant · PostgreSQL · Langfuse · React

![Chat interface showing cited answers and an expanded source passage](docs/screenshot.png)

<sub>Screenshot taken in offline demo mode (`LLM_PROVIDER=fake`): answers are the best-matching sentence from
the retrieved passage, and token/cost counters read 0 because no model is called. With Bedrock, Claude writes
the answers.</sub>

## Architecture

```
 React chat UI ──► FastAPI (async) ──► LangGraph agent ──► AWS Bedrock (Claude + Titan embeddings)
                       │                    │
                       │                    └──► Qdrant (vector search)
                       ├──► PostgreSQL (conversations, messages, document registry)
                       └──► Langfuse (traces, token usage, eval scores)
```

### Agent workflow (LangGraph)

```
contextualize ─► retrieve ─► grade ──(relevant passages)──► generate ─► END
                    ▲          │
                    │   (none relevant, rewrite budget left)
                    └─ rewrite ◄┘
```

| Node | What it does |
|---|---|
| `contextualize` | Rewrites a follow-up ("what about sick leave?") into a standalone query using chat history |
| `retrieve` | Top-k cosine search over Qdrant |
| `grade` | LLM keeps only the passages that help answer the question |
| `rewrite` | If nothing relevant came back, reformulates the query and retries retrieval |
| `generate` | Answers only from the kept passages, citing them as `[1]`, `[2]`; abstains when nothing relevant is found |

Citations returned by the API are the passages actually referenced in the answer, with source file, page,
chunk index, similarity score and a snippet.

## Project layout

```
backend/
  app/
    main.py            FastAPI app + lifespan wiring
    api/routes.py      REST endpoints
    services.py        ingestion and chat-turn logic
    db.py              SQLAlchemy async models (PostgreSQL)
    observability.py   Langfuse callbacks, token + cost accounting
    rag/
      loader.py        PDF / DOCX / Markdown / text parsing and chunking
      vectorstore.py   Qdrant index
      llm.py           Bedrock chat + embedding factories (and an offline fake)
      graph.py         LangGraph agent
      prompts.py       versioned prompts
  eval/
    dataset.jsonl      evaluation questions with expected sources and reference answers
    run_eval.py        evaluation runner and run-to-run comparison
  tests/               API tests (run offline)
frontend/              React (Vite) chat interface
sample_docs/           sample handbook + security policy used by the eval set
docker-compose.yml     Postgres, Qdrant, backend, frontend
```

## Quick start (Docker)

1. Enable a Claude model and `amazon.titan-embed-text-v2:0` in the AWS Bedrock console for your region.
2. Configure:
   ```bash
   cp .env.example .env
   # set AWS credentials / region, BEDROCK_CHAT_MODEL_ID, and optionally the Langfuse keys
   ```
3. Run:
   ```bash
   docker compose up --build
   ```
4. Open http://localhost:3000, upload documents from `sample_docs/` (or your own), and ask questions.
   API docs: http://localhost:8000/docs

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

## API

| Method | Path | Description |
|---|---|---|
| `POST` | `/api/documents` | Upload and index one or more files (`multipart/form-data`, field `files`) |
| `GET` | `/api/documents` | List indexed documents |
| `DELETE` | `/api/documents/{id}` | Remove a document and its vectors |
| `POST` | `/api/chat/stream` | Same request, streamed as Server-Sent Events (used by the UI, see below) |
| `POST` | `/api/chat` | `{question, conversation_id?}` → answer, citations, latency, tokens, cost |
| `GET` | `/api/conversations` | List conversations |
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
curl -N -X POST localhost:8000/api/chat/stream \
  -H "Content-Type: application/json" \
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

`backend/eval/dataset.jsonl` holds questions with expected source documents, must-include facts and a
reference answer, including an out-of-scope question that the assistant should decline.

```bash
cd backend
python -m eval.run_eval --label baseline
# change a prompt, chunking or retrieval setting, then compare:
python -m eval.run_eval --label k4 --k 4 --compare baseline
python -m eval.run_eval --label chunks500 --chunk-size 500 --compare baseline
```

Results are saved to `eval/results/<label>.json`; with Langfuse enabled, every eval question is traced
and its scores are attached to the trace so runs can be compared in the Langfuse UI.

### Metrics

| Metric | What it measures |
|---|---|
| Retrieval hit rate | A passage from an expected source document survived relevance grading |
| Citation precision | Share of cited passages that come from an expected source |
| Keyword recall | Share of must-include facts (e.g. "14", "2 weeks") present in the answer |
| Abstention accuracy | Out-of-scope questions answered with "not found" and no citations |
| Judge faithfulness / correctness | LLM-as-judge scores (1–5): claims supported by context; matches the reference |
| Latency p50 / p95 | End-to-end agent time per question |
| Avg tokens / cost | Tokens across all graph steps, priced with `PRICE_*_PER_MTOK` |

### Results

Bedrock results are pending: they will be added after the first run against AWS Bedrock with the
12-question sample set (`python -m eval.run_eval --label baseline`).

| Run | Model | k | Chunk size | Hit rate | Citation precision | Keyword recall | Abstention | Faithfulness | Correctness | p50 latency | Avg cost |
|---|---|---|---|---|---|---|---|---|---|---|---|
| baseline | Claude Opus 5.5 (Bedrock) | 6 | 1000 | — | — | — | — | — | — | — | — |

Offline mode (`LLM_PROVIDER=fake`) also runs the eval end to end and is used as a smoke test in CI, but
its scores reflect keyword matching and a stub judge, not model quality, so they are not reported here.

## Tests

```bash
cd backend
pytest
```

The tests run fully offline, as does CI. Offline mode uses keyword-hashing embeddings, an in-memory
Qdrant, SQLite and a stub model that answers with the best-matching source sentence.

## Configuration

All settings are environment variables; see [`.env.example`](.env.example). Key ones:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `bedrock` | `bedrock` or `fake` (offline) |
| `BEDROCK_CHAT_MODEL_ID` | `us.anthropic.claude-opus-5-5` | Answering model |
| `BEDROCK_GRADER_MODEL_ID` | chat model | Grading / rewriting / judging model |
| `BEDROCK_EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` | Embedding model |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `150` | Chunking |
| `RETRIEVAL_K` | `6` | Passages retrieved per query |
| `MAX_QUERY_REWRITES` | `1` | Retries with a reformulated query |
| `PRICE_INPUT_PER_MTOK` / `PRICE_OUTPUT_PER_MTOK` | `4` / `20` | Cost tracking (USD per 1M tokens) |
