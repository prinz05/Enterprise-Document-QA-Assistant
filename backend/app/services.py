"""Application services: document ingestion and the chat turn."""

import time
import uuid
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


async def chat_turn(
    session: AsyncSession,
    agent: RAGAgent,
    settings: Settings,
    *,
    question: str,
    conversation_id: str | None,
) -> dict:
    conversation = await session.get(db.Conversation, conversation_id) if conversation_id else None
    if conversation is None:
        conversation = db.Conversation(id=conversation_id or str(uuid.uuid4()), title=question[:80])
        session.add(conversation)
        await session.flush()

    rows = (
        await session.execute(
            select(db.Message.role, db.Message.content)
            .where(db.Message.conversation_id == conversation.id)
            .order_by(db.Message.created_at.desc())
            .limit(settings.history_turns * 2)
        )
    ).all()
    history = history_to_messages(list(reversed([(r.role, r.content) for r in rows])))

    session.add(db.Message(conversation_id=conversation.id, role="user", content=question))

    config, usage_cb = build_run_config(
        settings,
        session_id=conversation.id,
        tags=["chat", f"prompt:{PROMPT_VERSION}"],
        metadata={"prompt_version": PROMPT_VERSION, "retrieval_k": settings.retrieval_k},
    )
    started = time.perf_counter()
    result = await agent.ainvoke(question, history, config=config)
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
    session.add(assistant)
    conversation.updated_at = datetime.now(UTC)
    await session.commit()

    return {
        "conversation_id": conversation.id,
        "message_id": assistant.id,
        "answer": result["answer"],
        "citations": result.get("citations", []),
        "rewritten_query": result.get("query") if result.get("query") != question else None,
        "latency_ms": latency_ms,
        "usage": usage,
    }
