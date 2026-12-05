"""Application settings, loaded from environment variables / .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Enterprise Document Q&A Assistant"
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

    # --- RAG tuning -------------------------------------------------------
    chunk_size: int = 1000
    chunk_overlap: int = 150
    retrieval_k: int = 6
    max_query_rewrites: int = 1
    history_turns: int = 6
    max_upload_mb: int = 25

    # --- Langfuse (optional) ----------------------------------------------
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @property
    def grader_model_id(self) -> str:
        return self.bedrock_grader_model_id or self.bedrock_chat_model_id


@lru_cache
def get_settings() -> Settings:
    return Settings()
