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
| `grade` | LLM keeps only the passages that help answer the question |
| `rewrite` | If nothing relevant came back, reformulates the query and retries retrieval |
| `generate` | Answers only from the kept passages, citing them as `[1]`, `[2]`; abstains when nothing relevant is found |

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
