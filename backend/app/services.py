"""Application services: document ingestion and the chat turn."""

import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db
from app.config import Settings
from app.observability import build_run_config, flush_langfuse, summarize_usage
from app.rag.graph import RAGAgent, history_to_messages
from app.rag.loader import chunk_pages, extract_pages
from app.rag.prompts import PROMPT_VERSION
from app.rag.vectorstore import VectorIndex


def _now() -> datetime:
    return datetime.now(UTC)


async def ingest_file(
    session: AsyncSession,
    index: VectorIndex,
    settings: Settings,
    *,
    filename: str,
    content_type: str | None,
    data: bytes,
) -> db.Document:
    pages = extract_pages(filename, data)
    document_id = str(uuid.uuid4())
    chunks = chunk_pages(
        pages,
        document_id=document_id,
        source=filename,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    if not chunks:
        raise ValueError(f"No extractable text found in '{filename}'.")
    await index.add_documents(chunks)
    record = db.Document(
        id=document_id,
        filename=filename,
        content_type=content_type,
        num_pages=len(pages),
        num_chunks=len(chunks),
    )
    session.add(record)
    await session.commit()
    return record


# Graph nodes reported to the client as progress updates while a turn runs.
STATUS_NODES = {
    "contextualize": "Understanding the question",
    "retrieve": "Searching documents",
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
    question: str,
    conversation_id: str | None,
) -> AsyncIterator[dict]:
    """Run one chat turn, yielding events as it progresses.

    Events: ``conversation`` (id), ``status`` (graph step), ``token`` (answer text delta)
    and finally ``done`` with the saved message, citations, latency and usage.
    The turn is persisted only once the answer is complete.
    """
    asked_at = _now()
    conversation = await session.get(db.Conversation, conversation_id) if conversation_id else None
    if conversation is None:
        conversation = db.Conversation(id=conversation_id or str(uuid.uuid4()), title=question[:80])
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
    async for event in agent.astream_events(question, history, config=config):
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
    }


async def chat_turn(
    session: AsyncSession,
    agent: RAGAgent,
    settings: Settings,
    *,
    question: str,
    conversation_id: str | None,
) -> dict:
    """Non-streaming chat turn: runs the same event pipeline and returns the final result."""
    async for event in chat_turn_events(
        session, agent, settings, question=question, conversation_id=conversation_id
    ):
        if event["type"] == "done":
            return {k: v for k, v in event.items() if k != "type"}
    raise RuntimeError("Chat turn ended without a result")
