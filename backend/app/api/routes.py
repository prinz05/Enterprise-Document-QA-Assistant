import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from pathlib import Path, PurePath
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import db, services
from app.auth import DUMMY_HASH, create_token, current_user, hash_password, invited_email, verify_password
from app.config import Settings
from app.rag.graph import RAGAgent
from app.rag.loader import SUPPORTED_EXTENSIONS
from app.rag.vectorstore import VectorIndex
from app.ratelimit import auth_rate_limit, chat_rate_limit, upload_rate_limit
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationOut,
    Credentials,
    DocumentOut,
    DocumentUpdate,
    MessageOut,
    PasswordChange,
    PublicConfig,
    Registration,
    TokenOut,
    UserOut,
)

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
async def health(settings: Settings = Depends(get_settings), index: VectorIndex = Depends(get_index)) -> dict:
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "model": settings.bedrock_chat_model_id,
        "retrieval_mode": index.retrieval_mode.value,
        "reranker": settings.rerank_provider,
        "tracing": settings.langfuse_enabled,
    }


@router.get("/config", response_model=PublicConfig)
async def public_config(settings: Settings = Depends(get_settings)):
    """What the sign-in screen needs before anyone is signed in."""
    return PublicConfig(app_name=settings.app_name, allow_registration=settings.allow_registration)


@router.get("/health/ready")
async def ready(request: Request, index: VectorIndex = Depends(get_index)):
    """Readiness probe: succeeds only if Postgres and Qdrant answer."""
    checks: dict[str, str] = {}
    try:
        async with request.app.state.sessionmaker() as session:
            await session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        logger.exception("Readiness: database check failed")
        checks["database"] = "unavailable"
    try:
        await asyncio.to_thread(index.client.get_collections)
        checks["vector_store"] = "ok"
    except Exception:
        logger.exception("Readiness: vector store check failed")
        checks["vector_store"] = "unavailable"
    healthy = all(v == "ok" for v in checks.values())
    return JSONResponse({"status": "ok" if healthy else "unavailable", **checks}, status_code=200 if healthy else 503)


# ---- auth --------------------------------------------------------------
def _token_response(request: Request, user: db.User) -> TokenOut:
    settings: Settings = request.app.state.settings
    token = create_token(user.id, request.app.state.jwt_secret, settings.jwt_expire_minutes, user.session_version)
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@router.post("/auth/register", response_model=TokenOut, status_code=201, dependencies=[Depends(auth_rate_limit)])
async def register(
    body: Registration,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    email = body.email.strip().lower()
    if body.invite_token:
        # An admin's invitation works even when open registration is off, but only for the invited address.
        if invited_email(body.invite_token, request.app.state.jwt_secret) != email:
            raise HTTPException(400, "This invitation is invalid, has expired, or is for a different email address")
    else:
        if not settings.allow_registration:
            raise HTTPException(403, "Registration is by invitation only. Ask an administrator to invite you.")
        domains = [d.lower().lstrip("@") for d in settings.allowed_email_domains]
        if domains and email.rsplit("@", 1)[-1] not in domains:
            raise HTTPException(403, f"Registration is limited to these email domains: {', '.join(domains)}")
    if await session.scalar(select(db.User).where(db.User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    user = db.User(email=email, password_hash=hash_password(body.password))
    session.add(user)
    await session.commit()
    return _token_response(request, user)


@router.post("/auth/login", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
async def login(body: Credentials, request: Request, session: AsyncSession = Depends(get_session)):
    user = await session.scalar(select(db.User).where(db.User.email == body.email.strip().lower()))
    # Always run a hash verification so timing doesn't reveal whether the email exists.
    stored_hash = user.password_hash if user is not None else DUMMY_HASH
    password_ok = verify_password(body.password, stored_hash)
    if user is None or not password_ok:
        raise HTTPException(401, "Incorrect email or password")
    if not user.is_active:
        raise HTTPException(403, "This account has been disabled")
    return _token_response(request, user)


@router.post("/auth/change-password", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
async def change_password(
    body: PasswordChange,
    request: Request,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Change your own password. Other sign-ins end; the response carries a fresh token for this one.

    A wrong current password is a 400, not a 401, so the UI doesn't mistake it for an expired session.
    """
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Your current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(400, "Choose a password different from your current one")
    stored = await session.get(db.User, user.id)
    assert stored is not None
    stored.password_hash = hash_password(body.new_password)
    stored.session_version += 1  # ends every other sign-in; the token below belongs to the new version
    await session.commit()
    logger.info("User %s changed their password", stored.email)
    return _token_response(request, stored)


@router.post("/auth/logout-all", status_code=204)
async def sign_out_everywhere(user: db.User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """End every sign-in of this account, including the current one (lost or shared devices)."""
    stored = await session.get(db.User, user.id)
    assert stored is not None
    stored.session_version += 1
    await session.commit()
    logger.info("User %s signed out everywhere", stored.email)


@router.get("/auth/me", response_model=UserOut)
async def me(user: db.User = Depends(current_user)):
    return user


# ---- documents ---------------------------------------------------------
def _document_out(doc: db.Document, owner_email: str | None) -> DocumentOut:
    out = DocumentOut.model_validate(doc)
    out.owner_email = owner_email
    return out


async def _own_document(session: AsyncSession, document_id: str, user: db.User) -> db.Document:
    doc = await session.get(db.Document, document_id)
    if doc is None or doc.owner_id != user.id:
        raise HTTPException(404, "Document not found")
    return doc


async def _spool_upload(f: UploadFile, name: str, max_mb: int, directory: Path) -> Path:
    """Copy an upload to disk in chunks, rejecting it as soon as it passes the limit.

    Spooling keeps queued uploads out of memory; the file is read again (and deleted) when indexing starts.
    """
    limit = max_mb * 1024 * 1024
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex}.upload"
    size = 0
    try:
        with path.open("wb") as out:
            while chunk := await f.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"'{name}' exceeds {max_mb} MB")
                out.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


@router.post(
    "/documents",
    response_model=list[DocumentOut],
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(upload_rate_limit)],
)
async def upload_documents(
    request: Request,
    files: list[UploadFile],
    background: BackgroundTasks,
    visibility: Literal["private", "shared"] = Form("private"),
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
    settings: Settings = Depends(get_settings),
):
    """Accept the files and index them in the background; poll GET /documents for their status."""
    if settings.max_files_per_upload and len(files) > settings.max_files_per_upload:
        raise HTTPException(413, f"Upload at most {settings.max_files_per_upload} files at a time")
    names = [f.filename or "upload" for f in files]
    for name in names:
        if PurePath(name).suffix.lower() not in SUPPORTED_EXTENSIONS:
            raise HTTPException(415, f"'{name}' is not supported. Supported: {', '.join(sorted(SUPPORTED_EXTENSIONS))}")

    uploads: list[tuple[str, str | None, Path]] = []
    try:
        for f, name in zip(files, names, strict=True):
            path = await _spool_upload(f, name, settings.max_upload_mb, settings.upload_path)
            uploads.append((name, f.content_type, path))
        records = await services.create_documents(
            session, owner_id=user.id, visibility=visibility, files=[(n, c) for n, c, _ in uploads]
        )
    except BaseException:
        for _, _, path in uploads:  # nothing was queued: don't leave the files behind
            path.unlink(missing_ok=True)
        raise
    for record, (_, _, path) in zip(records, uploads, strict=True):
        background.add_task(
            services.process_document,
            request.app.state.sessionmaker,
            index,
            settings,
            request.app.state.ingest_semaphore,
            document_id=record.id,
            path=path,
        )
    return [_document_out(r, user.email) for r in records]


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(user: db.User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """The user's own documents (any status) plus documents others have shared (once ready)."""
    rows = await session.execute(
        select(db.Document, db.User.email)
        .join(db.User, db.User.id == db.Document.owner_id)
        .where(
            or_(
                db.Document.owner_id == user.id,
                (db.Document.visibility == "shared") & (db.Document.status == "ready"),
            )
        )
        .order_by(db.Document.created_at.desc())
    )
    return [_document_out(doc, email) for doc, email in rows.all()]


@router.patch("/documents/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: str,
    body: DocumentUpdate,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
):
    doc = await _own_document(session, document_id, user)
    doc.visibility = body.visibility
    await session.commit()
    if doc.status == "ready":  # still-processing documents pick up the change when they finish
        await asyncio.to_thread(index.set_visibility, document_id, body.visibility)
    return _document_out(doc, user.email)


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
):
    doc = await _own_document(session, document_id, user)
    # Vectors go first on purpose: if this fails the document stays listed and the delete can be retried,
    # whereas deleting the row first could leave searchable chunks that nobody can manage any more.
    await asyncio.to_thread(index.delete_document, document_id)
    await session.delete(doc)
    await session.commit()


# ---- chat --------------------------------------------------------------
async def _enforce_token_budget(session: AsyncSession, user: db.User, settings: Settings) -> None:
    budget = settings.daily_token_budget_per_user
    if budget and await services.tokens_used_today(session, user.id) >= budget:
        raise HTTPException(429, "You have reached today's usage limit. It resets at midnight UTC.")


async def _check_conversation(session: AsyncSession, conversation_id: str | None, user: db.User) -> None:
    if conversation_id:
        conversation = await session.get(db.Conversation, conversation_id)
        if conversation is None or conversation.user_id != user.id:
            raise HTTPException(404, "Conversation not found")


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(chat_rate_limit)])
async def chat(
    body: ChatRequest,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    agent: RAGAgent = Depends(get_agent),
    settings: Settings = Depends(get_settings),
):
    await _check_conversation(session, body.conversation_id, user)
    await _enforce_token_budget(session, user, settings)
    try:
        return await services.chat_turn(
            session,
            agent,
            settings,
            user_id=user.id,
            question=body.question.strip(),
            conversation_id=body.conversation_id,
        )
    except services.ConversationNotFound as exc:
        raise HTTPException(404, "Conversation not found") from exc


def _sse(event: dict) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"


@router.post("/chat/stream", dependencies=[Depends(chat_rate_limit)])
async def chat_stream(
    body: ChatRequest,
    request: Request,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    agent: RAGAgent = Depends(get_agent),
    settings: Settings = Depends(get_settings),
):
    """Server-Sent Events: ``conversation``, ``status``, ``token``, then ``done`` (or ``error``)."""
    await _check_conversation(session, body.conversation_id, user)
    await _enforce_token_budget(session, user, settings)

    async def events() -> AsyncIterator[str]:
        # The session lives inside the generator: it must outlive the endpoint function.
        async with request.app.state.sessionmaker() as stream_session:
            try:
                async for event in services.chat_turn_events(
                    stream_session,
                    agent,
                    settings,
                    user_id=user.id,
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
async def list_conversations(
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    result = await session.execute(
        select(db.Conversation)
        .where(db.Conversation.user_id == user.id)
        .order_by(db.Conversation.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return result.scalars().all()


async def _own_conversation(session: AsyncSession, conversation_id: str, user: db.User) -> db.Conversation:
    conversation = await session.get(db.Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(404, "Conversation not found")
    return conversation


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageOut])
async def conversation_messages(
    conversation_id: str,
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    await _own_conversation(session, conversation_id, user)
    result = await session.execute(
        select(db.Message)
        .where(db.Message.conversation_id == conversation_id)
        .order_by(db.Message.created_at)
        .limit(limit)
        .offset(offset)
    )
    return result.scalars().all()


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: str, user: db.User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    conversation = await _own_conversation(session, conversation_id, user)
    await session.delete(conversation)
    await session.commit()
