# Configuration

All settings are environment variables; see [`.env.example`](../.env.example). Key ones:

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
| `UPLOAD_DIR` | system temp folder | Where uploads wait on disk until indexed; files are deleted after processing |
| `OCR_ENABLED` | `false` | OCR for scanned PDF pages. Needs the Tesseract program and `requirements-ocr.txt`; in Docker build with `--build-arg INSTALL_OCR=true` |
| `ALLOW_REGISTRATION` | `true` | Allow new accounts to sign up |
| `AUTH_RATE_LIMIT_PER_MINUTE` | `20` | Login/register attempts per client IP per minute (`0` disables). In-process: with several replicas, also limit at your proxy |
| `RETRIEVAL_MODE` | `hybrid` | `hybrid` (vector + keyword) or `dense` |
| `RERANK_PROVIDER` | `none` | `none`, `bedrock` (needs `BEDROCK_RERANK_MODEL_ARN`) or `lexical` |
| `RERANK_CANDIDATES` | `20` | Passages retrieved for reranking |
| `SKIP_GRADING_RERANK_SCORE` | unset | With a reranker, skip the LLM relevance check when the top passage scores at least this; passages below it are dropped. Saves one model call per question |
| `LOG_FORMAT` | `text` | `json` writes one JSON object per log line, each tagged with a request id |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `150` | Chunking |
| `RETRIEVAL_K` | `6` | Passages passed on to grading per query |
| `MAX_QUERY_REWRITES` | `1` | Retries with a reformulated query |
| `RUN_MIGRATIONS` | `true` | Apply Alembic migrations on startup |
| `PRICE_INPUT_PER_MTOK` / `PRICE_OUTPUT_PER_MTOK` | `4` / `20` | Cost tracking (USD per 1M tokens) |

[Back to README](../README.md)
