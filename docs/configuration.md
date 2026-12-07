# Configuration

All settings are environment variables; see [`.env.example`](../.env.example). Key ones:

| Variable | Default | Purpose |
|---|---|---|
| `LLM_PROVIDER` | `bedrock` | `bedrock` or `fake` (offline) |
| `AWS_REGION` | `us-east-1` | Bedrock region |
| `BEDROCK_CHAT_MODEL_ID` | `us.anthropic.claude-opus-5-5` | Answering model |
| `BEDROCK_GRADER_MODEL_ID` | chat model | Grading / rewriting / judging model |
| `BEDROCK_RERANK_MODEL_ARN` | unset | Rerank model ARN, required when `RERANK_PROVIDER=bedrock` |
| `MAX_TOKENS` | `4096` | Maximum tokens in a generated answer |
| `BEDROCK_EMBEDDING_MODEL_ID` | `amazon.titan-embed-text-v2:0` | Embedding model |
| `EMBEDDING_DIM` | `1024` | Embedding size; must match the embedding model |
| `QDRANT_URL` | `http://localhost:6333` | Qdrant server |
| `QDRANT_API_KEY` | unset | API key for a secured Qdrant server |
| `QDRANT_COLLECTION` | `enterprise_docs` | Qdrant collection for document chunks |
| `DATABASE_URL` | `postgresql+asyncpg://rag:rag@localhost:5432/rag` | PostgreSQL connection (async driver) |
| `JWT_SECRET` | random per start | Signs login tokens; set a long random value in production |
| `JWT_EXPIRE_MINUTES` | `720` | How long a sign-in lasts (12 hours) |
| `CORS_ORIGINS` | `["http://localhost:5173","http://localhost:3000"]` | Browser origins allowed to call the API (JSON list) |
| `APP_NAME` | `Enterprise Document Q&A Assistant` | Title shown in the API docs |
| `MAX_UPLOAD_MB` | `25` | Largest accepted upload |
| `SUGGESTED_QUESTIONS` | empty | JSON list of example questions offered in an empty chat, shown to signed-in users. Empty shows none |
| `POSTGRES_HOST_PORT` / `QDRANT_HOST_PORT` | `5432` / `6333` | Host ports `docker compose` publishes the databases on (localhost only). Change one if Docker reports "ports are not available". If you run the backend outside Docker, point `DATABASE_URL` / `QDRANT_URL` at the new port |
| `UPLOAD_DIR` | system temp folder | Where uploads wait on disk until indexed; files are deleted after processing |
| `OCR_ENABLED` | `false` | OCR for scanned PDF pages. Needs the Tesseract program and `requirements-ocr.txt`; in Docker build with `--build-arg INSTALL_OCR=true` |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | unset | Creates this account as an admin at startup. If the account already exists it is promoted only when `ADMIN_PASSWORD` matches its current password (emails are not verified, so this stops a stranger who registered the address first from being promoted). An existing password is never changed; an account that is already an admin is left alone. Remove `ADMIN_PASSWORD` once the admin exists |
| `ALLOW_REGISTRATION` | `true` | Allow anyone to sign themselves up. Set `false` for invitation-only: admins then create invite links in the Admin panel |
| `CHAT_RATE_LIMIT_PER_MINUTE` | `20` | Questions per signed-in user per minute (`0` = unlimited). Streaming and non-streaming chat share it |
| `UPLOAD_RATE_LIMIT_PER_HOUR` / `MAX_FILES_PER_UPLOAD` | `30` / `20` | Upload requests per user per hour, and files per request |
| `FEEDBACK_RATE_LIMIT_PER_MINUTE` | `60` | Thumbs up / down clicks per user per minute (`0` = unlimited) |
| `DAILY_TOKEN_BUDGET_PER_USER` | `0` | Most tokens (input + output) a user may use per UTC day; further questions get `429` until midnight UTC. `0` = unlimited, so set it in production to cap your Bedrock bill |
| `MAX_CONCURRENT_CHATS_PER_USER` / `DAILY_INDEXED_CHUNKS_PER_USER` | `2` / `0` | Questions one user may have running at once (so parallel requests cannot slip past the daily token budget), and chunks one user may index per UTC day (embedding cost scales with chunks; `0` = unlimited) |
| `ALLOWED_EMAIL_DOMAINS` | empty | JSON list such as `["company.com"]`: only these domains may sign themselves up. Invited emails are exempt |
| `APP_BASE_URL` / `INVITE_EXPIRE_HOURS` | `http://localhost:3000` / `168` | Address used in invitation links, and how long they last |
| `MAIL_PROVIDER` | `console` | `console` (log emails, development only), `smtp` or `none`. `smtp` needs `SMTP_HOST` and uses `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS` (true) |
| `REQUIRE_EMAIL_VERIFICATION` | `false` | New self-registered accounts must click an emailed link before they can sign in, and sign-up answers the same whether or not the address is taken. Invited and existing accounts are exempt. `VERIFY_EXPIRE_HOURS` (24) / `RESET_EXPIRE_MINUTES` (60) set link lifetimes |
| `AUTH_RATE_LIMIT_PER_MINUTE` | `20` | Login/register attempts per client IP per minute (`0` disables). In-process: with several replicas, also limit at your proxy |
| `RETRIEVAL_MODE` | `hybrid` | `hybrid` (vector + keyword) or `dense` |
| `RERANK_PROVIDER` | `none` | `none`, `bedrock` (needs `BEDROCK_RERANK_MODEL_ARN`) or `lexical` |
| `RERANK_CANDIDATES` | `20` | Passages retrieved for reranking |
| `SKIP_GRADING_RERANK_SCORE` | unset | With a reranker, skip the LLM relevance check when the top passage scores at least this; passages below it are dropped. Saves one model call per question |
| `ENVIRONMENT` | `development` | `production` makes the server refuse to start (and list why) if `JWT_SECRET` is missing or shorter than 32 characters, the database password is the default `rag`, `LLM_PROVIDER=fake`, `APP_BASE_URL` points at localhost, `MAIL_PROVIDER=console`, or `MAIL_PROVIDER=smtp` without `SMTP_HOST` |
| `POSTGRES_PASSWORD` | `rag` | Used by `docker compose` for the database and the backend's `DATABASE_URL`. Set it before the first start: an existing database keeps the password it was created with (change it with `ALTER USER`), and use letters and digits only |
| `LOG_FORMAT` | `text` | `json` writes one JSON object per log line, each tagged with a request id |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `150` | Chunking |
| `HISTORY_TURNS` | `6` | Earlier question/answer pairs sent to the model for follow-up questions |
| `RETRIEVAL_K` | `6` | Passages passed on to grading per query |
| `MAX_QUERY_REWRITES` | `1` | Retries with a reformulated query |
| `RUN_MIGRATIONS` | `true` | Apply Alembic migrations on startup |
| `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | unset | Set both to turn on Langfuse tracing |
| `LANGFUSE_HOST` | `https://cloud.langfuse.com` | Langfuse server (change for self-hosted) |
| `PRICE_INPUT_PER_MTOK` / `PRICE_OUTPUT_PER_MTOK` | `4` / `20` | Cost tracking (USD per 1M tokens) |

[Back to README](../README.md)
