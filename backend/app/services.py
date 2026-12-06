"""Application services: document ingestion and the chat turn."""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import db
from app.config import Settings
from app.observability import build_run_config, flush_langfuse, summarize_usage, trace_id_of
from app.rag.graph import RAGAgent, history_to_messages
from app.rag.loader import chunk_pages, extract_pages
from app.rag.prompts import PROMPT_VERSION
from app.rag.vectorstore import VectorIndex

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(UTC)


INTERRUPTED_ERROR = "The server restarted while this file was processing. Please upload it again."


class ConversationNotFound(Exception):
    pass


async def chunks_indexed_today(session: AsyncSession, user_id: str) -> int:
    """Passages this user's uploads have been split into since midnight UTC (what embedding costs scale with)."""
    midnight = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    total = await session.scalar(
        select(func.coalesce(func.sum(db.Document.num_chunks), 0)).where(
            db.Document.owner_id == user_id, db.Document.created_at >= midnight
        )
    )
    return int(total or 0)


async def tokens_used_today(session: AsyncSession, user_id: str) -> int:
    """Input + output tokens this user's answers have used since midnight UTC."""
    midnight = _now().replace(hour=0, minute=0, second=0, microsecond=0)
    total = await session.scalar(
        select(func.coalesce(func.sum(db.Message.input_tokens + db.Message.output_tokens), 0))
        .join(db.Conversation, db.Conversation.id == db.Message.conversation_id)
        .where(db.Conversation.user_id == user_id, db.Message.created_at >= midnight)
    )
    return int(total or 0)


async def create_documents(
    session: AsyncSession,
    *,
    owner_id: str,
    visibility: str,
    files: list[tuple[str, str | None]],
) -> list[db.Document]:
    """Register uploads as "processing"; the heavy work happens in process_document."""
    records = [
        db.Document(owner_id=owner_id, filename=name, content_type=ctype, visibility=visibility, status="processing")
        for name, ctype in files
    ]
    session.add_all(records)
    await session.commit()
    return records


async def process_document(
    sessionmaker: async_sessionmaker,
    index: VectorIndex,
    settings: Settings,
    semaphore: asyncio.Semaphore,
    *,
    document_id: str,
    path: Path,
) -> None:
    """Background task: parse, chunk, embed and index one spooled upload, then record the outcome.

    The spooled file is always deleted when this finishes, whatever the outcome.
    """
    try:
        await _process_document(sessionmaker, index, settings, semaphore, document_id=document_id, path=path)
    finally:
        path.unlink(missing_ok=True)


async def _process_document(
    sessionmaker: async_sessionmaker,
    index: VectorIndex,
    settings: Settings,
    semaphore: asyncio.Semaphore,
    *,
    document_id: str,
    path: Path,
) -> None:
    async with semaphore, sessionmaker() as session:
        record = await session.get(db.Document, document_id)
        if record is None:  # deleted before processing started
            return
        filename, indexed_visibility = record.filename, record.visibility
        try:
            # Parsing large PDFs is CPU-bound: keep it off the event loop.
            data = await asyncio.to_thread(path.read_bytes)
            pages = await asyncio.to_thread(partial(extract_pages, filename, data, ocr=settings.ocr_enabled))
            chunks = chunk_pages(
                pages,
                document_id=document_id,
                source=filename,
                chunk_size=settings.chunk_size,
                chunk_overlap=settings.chunk_overlap,
                extra_metadata={"owner_id": record.owner_id, "visibility": indexed_visibility},
            )
            if not chunks:
                raise ValueError("No extractable text found in this file.")
            await index.add_documents(chunks)
            error = None
        except ValueError as exc:  # unreadable or unsupported content: show the reason to the user
            error = str(exc)
        except Exception:
            logger.exception("Indexing document %s failed", document_id)
            error = "Indexing failed. Please try again."

        # Re-read: the document may have been deleted or re-shared while it was being indexed.
        session.expire_all()
        current = await session.get(db.Document, document_id)
        if current is None or error:
            await asyncio.to_thread(index.delete_document, document_id)  # remove any partially written chunks
        if current is None:
            return
        if error:
            current.status, current.error = "failed", error
        else:
            if current.visibility != indexed_visibility:
                await asyncio.to_thread(index.set_visibility, document_id, current.visibility)
            current.status = "ready"
            current.num_pages = len(pages)
            current.num_chunks = len(chunks)
        await session.commit()


async def ensure_admin(sessionmaker: async_sessionmaker, settings: Settings) -> None:
    """Create the admin named by ADMIN_EMAIL, or promote that account if it already exists.

    Emails are not verified, so anyone could have registered the admin's address first. An existing
    account is therefore promoted only when ADMIN_PASSWORD is set and matches that account's current
    password. An existing password is never changed. An account that is already an admin is left alone.
    """
    if not settings.admin_email:
        return
    from app.auth import ahash_password, averify_password  # local import: auth imports db

    email = settings.admin_email.strip().lower()
    async with sessionmaker() as session:
        user = await session.scalar(select(db.User).where(db.User.email == email))
        if user is None:
            if not settings.admin_password or len(settings.admin_password) < 8:
                logger.warning("ADMIN_EMAIL is set but ADMIN_PASSWORD is missing or too short: no admin created.")
                return
            admin_hash = await ahash_password(settings.admin_password)
            session.add(db.User(email=email, password_hash=admin_hash, is_admin=True))
            logger.info("Created admin account %s", email)
        else:
            password = settings.admin_password
            proven = bool(password) and await averify_password(password or "", user.password_hash)
            if not proven:
                if user.is_admin:
                    logger.info("Account %s is already an admin", email)
                else:
                    logger.warning(
                        "ADMIN_EMAIL %s is an existing, non-admin account: not promoted, because ADMIN_PASSWORD is "
                        "missing or is not that account's password.",
                        email,
                    )
                return
            user.is_admin, user.is_active = True, True
            logger.info("Account %s is an admin", email)
        await session.commit()


def remove_stale_uploads(directory: Path, max_age_hours: int = 24) -> int:
    """Delete spooled uploads left behind by a crash. Their documents are marked failed on startup anyway."""
    if not directory.is_dir():
        return 0
    cutoff = time.time() - max_age_hours * 3600
    removed = 0
    for path in directory.glob("*.upload"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


async def fail_interrupted_documents(sessionmaker: async_sessionmaker) -> None:
    """On startup, uploads left "processing" by a restart can never finish: mark them failed."""
    async with sessionmaker() as session:
        await session.execute(
            update(db.Document)
            .where(db.Document.status == "processing")
            .values(status="failed", error=INTERRUPTED_ERROR)
        )
        await session.commit()


# Graph nodes reported to the client as progress updates while a turn runs.
STATUS_NODES = {
    "contextualize": "Understanding the question",
    "retrieve": "Searching documents",
    "rerank": "Ranking the best passages",
    "grade": "Checking relevance",
    "rewrite": "Rephrasing the search",
    "generate": "Writing the answer",
}


def _chunk_text(chunk) -> str:
    """Text of a streamed message chunk (Bedrock Converse sends a list of content blocks)."""
    content = chunk.content
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


async def chat_turn_events(
    session: AsyncSession,
    agent: RAGAgent,
    settings: Settings,
    *,
    user_id: str,
    question: str,
    conversation_id: str | None,
) -> AsyncIterator[dict]:
    """Run one chat turn, yielding events as it progresses.

    Events: ``conversation`` (id), ``status`` (graph step), ``token`` (answer text delta)
    and finally ``done`` with the saved message, citations, latency and usage.
    The turn is persisted only once the answer is complete.
    """
    asked_at = _now()
    if conversation_id:
        # Continuing a conversation: it must exist and belong to this user. Ids are never client-chosen.
        conversation = await session.get(db.Conversation, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            raise ConversationNotFound(conversation_id)
    else:
        conversation = db.Conversation(id=str(uuid.uuid4()), user_id=user_id, title=question[:80])
        session.add(conversation)
        await session.flush()
    yield {"type": "conversation", "conversation_id": conversation.id}

    rows = (
        await session.execute(
            select(db.Message.role, db.Message.content)
            .where(db.Message.conversation_id == conversation.id)
            .order_by(db.Message.created_at.desc())
            .limit(settings.history_turns * 2)
        )
    ).all()
    history = history_to_messages(list(reversed([(r.role, r.content) for r in rows])))

    config, usage_cb = build_run_config(
        settings,
        session_id=conversation.id,
        tags=["chat", f"prompt:{PROMPT_VERSION}"],
        metadata={"prompt_version": PROMPT_VERSION, "retrieval_k": settings.retrieval_k},
    )
    started = time.perf_counter()
    result: dict | None = None
    async for event in agent.astream_events(question, history, config=config, user_id=user_id):
        kind = event["event"]
        node = event.get("metadata", {}).get("langgraph_node")
        if kind == "on_chain_start" and event["name"] in STATUS_NODES and node == event["name"]:
            yield {"type": "status", "step": node, "label": STATUS_NODES[node]}
        elif kind == "on_chat_model_stream" and node == "generate":
            text = _chunk_text(event["data"]["chunk"])
            if text:
                yield {"type": "token", "text": text}
        elif kind == "on_chain_end" and not event.get("parent_ids"):
            result = event["data"]["output"]
    if result is None:
        raise RuntimeError("Agent finished without a result")

    latency_ms = int((time.perf_counter() - started) * 1000)
    usage = summarize_usage(usage_cb, settings)
    flush_langfuse(settings)

    assistant = db.Message(
        conversation_id=conversation.id,
        role="assistant",
        content=result["answer"],
        citations=result.get("citations", []),
        latency_ms=latency_ms,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cost_usd=usage["cost_usd"],
    )
    session.add(db.Message(conversation_id=conversation.id, role="user", content=question, created_at=asked_at))
    session.add(assistant)
    conversation.updated_at = _now()
    await session.commit()

    yield {
        "type": "done",
        "conversation_id": conversation.id,
        "message_id": assistant.id,
        "answer": result["answer"],
        "citations": result.get("citations", []),
        "rewritten_query": result.get("query") if result.get("query") != question else None,
        "latency_ms": latency_ms,
        "usage": usage,
        "trace_id": trace_id_of(config),
    }


async def chat_turn(
    session: AsyncSession,
    agent: RAGAgent,
    settings: Settings,
    *,
    user_id: str,
    question: str,
    conversation_id: str | None,
) -> dict:
    """Non-streaming chat turn: runs the same event pipeline and returns the final result."""
    async for event in chat_turn_events(
        session, agent, settings, user_id=user_id, question=question, conversation_id=conversation_id
    ):
        if event["type"] == "done":
            return {k: v for k, v in event.items() if k != "type"}
    raise RuntimeError("Chat turn ended without a result")
