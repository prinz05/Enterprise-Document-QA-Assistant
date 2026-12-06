"""Langfuse tracing and token / cost accounting."""

import logging
import os

from langchain_core.callbacks import UsageMetadataCallbackHandler

from app.config import Settings

logger = logging.getLogger(__name__)


def configure_langfuse(settings: Settings) -> None:
    """Expose Langfuse credentials as the env vars the Langfuse SDK reads."""
    if not settings.langfuse_enabled:
        return
    os.environ.setdefault("LANGFUSE_PUBLIC_KEY", settings.langfuse_public_key or "")
    os.environ.setdefault("LANGFUSE_SECRET_KEY", settings.langfuse_secret_key or "")
    os.environ.setdefault("LANGFUSE_HOST", settings.langfuse_host)


def langfuse_handler(settings: Settings):
    """Return a Langfuse LangChain callback handler, or None if tracing is off."""
    if not settings.langfuse_enabled:
        return None
    try:
        from langfuse.langchain import CallbackHandler  # Langfuse SDK v3+

        return CallbackHandler()
    except Exception as exc:  # tracing must never break the request path
        logger.warning("Langfuse disabled: %s", exc)
        return None


def flush_langfuse(settings: Settings) -> None:
    if not settings.langfuse_enabled:
        return
    try:
        from langfuse import get_client

        get_client().flush()
    except Exception as exc:
        logger.warning("Langfuse flush failed: %s", exc)


def build_run_config(
    settings: Settings,
    *,
    session_id: str | None = None,
    tags: list[str] | None = None,
    metadata: dict | None = None,
) -> tuple[dict, UsageMetadataCallbackHandler]:
    """Build the LangGraph run config: Langfuse tracing + a token usage collector."""
    usage = UsageMetadataCallbackHandler()
    callbacks = [usage]
    handler = langfuse_handler(settings)
    if handler is not None:
        callbacks.append(handler)
    meta = dict(metadata or {})
    if session_id:
        meta["langfuse_session_id"] = session_id
    if tags:
        meta["langfuse_tags"] = tags
    return {"callbacks": callbacks, "metadata": meta, "run_name": "rag_agent"}, usage


def trace_id_of(config: dict) -> str | None:
    """The Langfuse trace id of a finished run, or None when tracing is off."""
    for callback in config.get("callbacks", []):
        trace_id = getattr(callback, "last_trace_id", None)
        if isinstance(trace_id, str):
            return trace_id
    return None


def summarize_usage(usage: UsageMetadataCallbackHandler, settings: Settings) -> dict:
    input_tokens = sum(u.get("input_tokens", 0) for u in usage.usage_metadata.values())
    output_tokens = sum(u.get("output_tokens", 0) for u in usage.usage_metadata.values())
    cost = (
        input_tokens * settings.price_input_per_mtok + output_tokens * settings.price_output_per_mtok
    ) / 1_000_000
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "cost_usd": round(cost, 6)}
