# Enterprise Document Q&A Assistant (RAG)

A retrieval-augmented assistant that answers questions over internal documents **with cited sources**.
Documents are chunked, embedded and indexed in **Qdrant**; a multi-step **LangGraph** agent running on
**AWS Bedrock** retrieves, grades and answers; **FastAPI** serves it asynchronously, **PostgreSQL**
stores conversation history, and a **React** chat UI shows answers with expandable source passages.
**Langfuse** tracing and an **evaluation set** track answer quality, latency and cost across prompt and
retrieval changes.

**Stack:** Python · FastAPI · LangChain · LangGraph · AWS Bedrock · Qdrant · PostgreSQL · Langfuse · React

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
| `POST` | `/api/chat` | `{question, conversation_id?}` → answer, citations, latency, tokens, cost |
| `GET` | `/api/conversations` | List conversations |
| `GET` | `/api/conversations/{id}/messages` | Conversation history |
| `DELETE` | `/api/conversations/{id}` | Delete a conversation |
| `GET` | `/api/health` | Health and config |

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

Metrics: retrieval hit rate, citation precision, keyword recall, abstention accuracy, LLM-judge
faithfulness and correctness (1–5), p50/p95 latency, average tokens and cost per question.
Results are saved to `eval/results/<label>.json`; with Langfuse enabled, every eval question is traced
and its scores are attached to the trace so runs can be compared in the Langfuse UI.

## Tests

```bash
cd backend
pytest
```

The tests run fully offline (fake model, in-memory Qdrant, SQLite), as does CI.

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
