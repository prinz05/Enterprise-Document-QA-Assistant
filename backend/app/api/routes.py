import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db, services
from app.config import Settings
from app.rag.graph import RAGAgent
from app.rag.loader import UnsupportedFileError
from app.rag.vectorstore import VectorIndex
from app.schemas import ChatRequest, ChatResponse, ConversationOut, DocumentOut, MessageOut

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_index(request: Request) -> VectorIndex:
    return request.app.state.index


def get_agent(request: Request) -> RAGAgent:
    return request.app.state.agent


@router.get("/health")
async def health(settings: Settings = Depends(get_settings)) -> dict:
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": settings.bedrock_chat_model_id,
        "tracing": settings.langfuse_enabled,
    }


# ---- documents ---------------------------------------------------------
@router.post("/documents", response_model=list[DocumentOut], status_code=201)
async def upload_documents(
    files: list[UploadFile],
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
    settings: Settings = Depends(get_settings),
):
    created = []
    for f in files:
        data = await f.read()
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(413, f"'{f.filename}' exceeds {settings.max_upload_mb} MB")
        try:
            created.append(
                await services.ingest_file(
                    session,
                    index,
                    settings,
                    filename=f.filename or "upload",
                    content_type=f.content_type,
                    data=data,
                )
            )
        except UnsupportedFileError as exc:
            raise HTTPException(415, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return created


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(db.Document).order_by(db.Document.created_at.desc()))
    return result.scalars().all()


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
):
    doc = await session.get(db.Document, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    index.delete_document(document_id)
    await session.delete(doc)
    await session.commit()


# ---- chat --------------------------------------------------------------
@router.post("/chat", response_model=ChatResponse)
async def chat(
    body: ChatRequest,
    session: AsyncSession = Depends(get_session),
    agent: RAGAgent = Depends(get_agent),
    settings: Settings = Depends(get_settings),
):
    return await services.chat_turn(
        session, agent, settings, question=body.question.strip(), conversation_id=body.conversation_id
    )


def _sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"


@router.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    request: Request,
    agent: RAGAgent = Depends(get_agent),
    settings: Settings = Depends(get_settings),
):
    """Server-Sent Events: ``conversation``, ``status``, ``token``, then ``done`` (or ``error``)."""

    async def events() -> AsyncIterator[str]:
        # The session lives inside the generator: it must outlive the endpoint function.
        async with request.app.state.sessionmaker() as session:
            try:
                async for event in services.chat_turn_events(
                    session,
                    agent,
                    settings,
                    question=body.question.strip(),
                    conversation_id=body.conversation_id,
                ):
                    yield _sse(event)
            except Exception:
                logger.exception("Streaming chat turn failed")
                yield _sse({"type": "error", "detail": "The assistant failed to answer. Please try again."})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(session: AsyncSession = Depends(get_session)):
    result = await session.execute(
        select(db.Conversation).order_by(db.Conversation.updated_at.desc()).limit(100)
    )
    return result.scalars().all()


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def conversation_messages(conversation_id: str, session: AsyncSession = Depends(get_session)):
    if await session.get(db.Conversation, conversation_id) is None:
        raise HTTPException(404, "Conversation not found")
    result = await session.execute(
        select(db.Message)
        .where(db.Message.conversation_id == conversation_id)
        .order_by(db.Message.created_at)
    )
    return result.scalars().all()


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, session: AsyncSession = Depends(get_session)):
    conversation = await session.get(db.Conversation, conversation_id)
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    await session.delete(conversation)
    await session.commit()
