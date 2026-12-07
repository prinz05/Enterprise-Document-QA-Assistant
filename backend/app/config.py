"""Application settings, loaded from environment variables / .env."""

import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Enterprise Document Q&A Assistant"
    # "production" makes the server refuse to start with insecure defaults (see production_problems()).
    environment: str = "development"
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # --- LLM / embeddings -------------------------------------------------
    # "bedrock" for real AWS Bedrock calls, "fake" for offline dev & tests.
    llm_provider: str = "bedrock"
    aws_region: str = "us-east-1"
    bedrock_chat_model_id: str = "us.anthropic.claude-opus-5-5"
    # Model used for relevance grading / query rewriting / eval judging.
    # Defaults to the chat model; point it at a cheaper model to cut cost.
    bedrock_grader_model_id: str | None = None
    bedrock_embedding_model_id: str = "amazon.titan-embed-text-v2:0"
    embedding_dim: int = 1024
    max_tokens: int = 4096

    # Pricing used for cost tracking (USD per 1M tokens). Check AWS Bedrock pricing
    # for your model + region and override these in .env.
    price_input_per_mtok: float = 4.0
    price_output_per_mtok: float = 20.0

    # --- Vector store -----------------------------------------------------
    # Use ":memory:" for an in-process Qdrant (tests / quick demos).
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str | None = None
    qdrant_collection: str = "enterprise_docs"

    # --- Database ---------------------------------------------------------
    database_url: str = "postgresql+asyncpg://rag:rag@localhost:5432/rag"
    # Apply Alembic migrations on startup. Turn off if you run `alembic upgrade head` in your deploy step.
    run_migrations: bool = True

    # --- Auth -------------------------------------------------------------
    # Secret for signing login tokens. Set it in production; if unset, a random one is generated
    # at startup and every user is logged out whenever the server restarts.
    jwt_secret: str | None = None
    jwt_expire_minutes: int = 720
    allow_registration: bool = True
    # Creates this account as an admin at startup if it does not exist (or promotes it if it does).
    # The password is only used when creating the account; it never overwrites an existing one.
    admin_email: str | None = None
    admin_password: str | None = None
    # Max login/register attempts per client IP per minute (0 disables the limit).
    auth_rate_limit_per_minute: int = 20
    # Per signed-in user. Every question costs model calls, so these protect your bill. 0 disables a limit.
    chat_rate_limit_per_minute: int = 20
    upload_rate_limit_per_hour: int = 30
    # Thumbs up / down clicks per user per minute; cheap, but each one is a database write.
    feedback_rate_limit_per_minute: int = 60
    max_files_per_upload: int = 20
    # Most tokens (input + output) one user may use per UTC day. 0 = unlimited.
    daily_token_budget_per_user: int = 0
    # Questions one user may have running at once, so parallel requests can't slip past the daily budget.
    max_concurrent_chats_per_user: int = 2
    # Chunks (what embedding costs scale with) one user may index per UTC day. 0 = unlimited.
    daily_indexed_chunks_per_user: int = 0
    # Only these email domains may register themselves (empty = any). Invited emails are exempt.
    allowed_email_domains: list[str] = []
    # Invitation links created by admins stay valid this long.
    invite_expire_hours: int = 168
    # Public address of the web app, used in links (invitations and emails).
    app_base_url: str = "http://localhost:3000"
    # New self-registered accounts must click a link emailed to them before they can sign in.
    # Also makes sign-up answers identical whether or not the email already has an account.
    require_email_verification: bool = False

    # --- Email (verification links, password resets) ----------------------
    # "console" only logs the email (development), "smtp" sends it, "none" sends nothing.
    mail_provider: str = "console"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str = "no-reply@localhost"
    smtp_starttls: bool = True
    reset_expire_minutes: int = 60
    verify_expire_hours: int = 24

    # --- RAG tuning -------------------------------------------------------
    chunk_size: int = 1000
    chunk_overlap: int = 150
    retrieval_k: int = 6
    max_query_rewrites: int = 1
    history_turns: int = 6
    max_upload_mb: int = 25
    # Example questions offered in an empty chat (JSON list, empty = none). Only signed-in users see them.
    suggested_questions: list[str] = []
    # Read scanned PDF pages (no text layer) with Tesseract OCR. Needs the optional packages in
    # requirements-ocr.txt and the Tesseract program (docker: build with INSTALL_OCR=true).
    ocr_enabled: bool = False
    # Where uploads wait on disk until they are indexed. Empty = a folder in the system temp directory.
    upload_dir: str = ""
    # "hybrid" = dense vectors + keyword (BM25-style sparse) vectors fused with RRF; "dense" = vectors only.
    retrieval_mode: str = "hybrid"
    # Reranking: "none", "bedrock" (needs bedrock_rerank_model_arn) or "lexical" (offline keyword overlap).
    rerank_provider: str = "none"
    bedrock_rerank_model_arn: str | None = None
    # With a reranker, this many candidates are retrieved and reranked down to retrieval_k.
    rerank_candidates: int = 20
    # With a reranker: if the best passage scores at least this, skip the LLM relevance check and keep
    # every passage at or above it. Saves one model call per question. None = always grade.
    skip_grading_rerank_score: float | None = None

    # --- Logging ----------------------------------------------------------
    # "text" for readable logs, "json" for one JSON object per line (log aggregators).
    log_format: str = "text"

    # --- Langfuse (optional) ----------------------------------------------
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @property
    def cookie_secure(self) -> bool:
        """Mark the sign-in cookie HTTPS-only whenever the app is served over HTTPS."""
        return self.app_base_url.lower().startswith("https://")

    def production_problems(self) -> list[str]:
        """Insecure settings that must not reach production. Empty when ENVIRONMENT is not "production"."""
        if self.environment.lower() != "production":
            return []
        problems = []
        if not self.jwt_secret or len(self.jwt_secret.encode()) < 32:
            problems.append("JWT_SECRET must be set to a random value of at least 32 characters")
        try:
            database_password = make_url(self.database_url).password
        except Exception:
            database_password = None
        if database_password in (None, "", "rag"):
            problems.append("DATABASE_URL must use a real database password (not the default 'rag')")
        if self.llm_provider == "fake":
            problems.append("LLM_PROVIDER=fake is for offline demos only")
        if not self.cookie_secure and "localhost" not in self.app_base_url:
            problems.append("APP_BASE_URL should be an https:// address so the sign-in cookie is marked Secure")
        if "localhost" in self.app_base_url or "127.0.0.1" in self.app_base_url:
            problems.append("APP_BASE_URL still points at localhost: emailed and invitation links would not work")
        if self.mail_provider == "console":
            problems.append("MAIL_PROVIDER=console only logs emails: use smtp so password resets can reach users")
        if self.mail_provider == "smtp" and not self.smtp_host:
            problems.append("MAIL_PROVIDER=smtp requires SMTP_HOST")
        return problems

    @property
    def upload_path(self) -> Path:
        return Path(self.upload_dir) if self.upload_dir else Path(tempfile.gettempdir()) / "docqa-uploads"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def grader_model_id(self) -> str:
        return self.bedrock_grader_model_id or self.bedrock_chat_model_id


@lru_cache
def get_settings() -> Settings:
    return Settings()
