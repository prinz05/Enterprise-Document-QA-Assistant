import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import db, linktokens, services
from app.auth import (
    DUMMY_HASH,
    SESSION_COOKIE,
    ahash_password,
    averify_password,
    create_token,
    current_user,
)
from app.config import Settings
from app.rag.graph import RAGAgent
from app.rag.loader import SUPPORTED_EXTENSIONS, UnsupportedFileError, validate_upload
from app.rag.vectorstore import VectorIndex
from app.ratelimit import auth_rate_limit, chat_rate_limit, feedback_rate_limit, upload_rate_limit
from app.schemas import (
    ChatRequest,
    ChatResponse,
    ConversationOut,
    Credentials,
    DocumentOut,
    DocumentUpdate,
    EmailRequest,
    Feedback,
    FeedbackOut,
    MessageOut,
    PasswordChange,
    PublicConfig,
    Registration,
    ResetConfirm,
    TokenOut,
    TokenRequest,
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
def _token_response(request: Request, user: db.User, status_code: int = 200) -> JSONResponse:
    """The sign-in answer: the token in the body (for API clients) and in an HttpOnly cookie (for the web app,
    which keeps no token in JavaScript-readable storage)."""
    settings: Settings = request.app.state.settings
    token = create_token(user.id, request.app.state.jwt_secret, settings.jwt_expire_minutes, user.session_version)
    body = TokenOut(access_token=token, user=UserOut.model_validate(user)).model_dump(mode="json")
    response = JSONResponse(body, status_code=status_code)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=settings.jwt_expire_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/api",
    )
    return response


@router.post("/auth/logout", status_code=204)
async def sign_out(response: Response):
    """Forget the sign-in cookie on this device. (The token itself stays valid until it expires; use
    ``/auth/logout-all`` to cancel every token.)"""
    response.delete_cookie(SESSION_COOKIE, path="/api")


@router.post("/auth/register", response_model=None, status_code=201, dependencies=[Depends(auth_rate_limit)])
async def register(
    body: Registration,
    request: Request,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    email = body.email.strip().lower()
    if body.invite_token:
        # An admin's invitation works even when open registration is off, but only for the invited address.
        invite = await linktokens.lookup(session, body.invite_token, "invite")
        if invite is None or invite.subject != email:
            raise HTTPException(400, "This invitation is invalid, has expired, or is for a different email address")
    else:
        if not settings.allow_registration:
            raise HTTPException(403, "Registration is by invitation only. Ask an administrator to invite you.")
        domains = [d.lower().lstrip("@") for d in settings.allowed_email_domains]
        if domains and email.rsplit("@", 1)[-1] not in domains:
            raise HTTPException(403, f"Registration is limited to these email domains: {', '.join(domains)}")
    password_hash = await ahash_password(body.password)  # always hash, so timing doesn't reveal an existing account
    existing = await session.scalar(select(db.User).where(db.User.email == email))
    if settings.require_email_verification and not body.invite_token:
        # Identical answer whether or not the address already has an account: nothing to enumerate.
        if existing is None:
            user = db.User(email=email, password_hash=password_hash, email_verified=False)
            session.add(user)
            await session.commit()
            background.add_task(_send_verification, request.app, user.id, email, _client(request))
        return JSONResponse({"status": "verification_sent", "detail": VERIFY_NOTICE}, status_code=202)
    if existing:
        raise HTTPException(409, "An account with this email already exists")
    user = db.User(email=email, password_hash=password_hash)  # invited addresses count as verified
    session.add(user)
    await session.commit()
    if body.invite_token:
        invite = await linktokens.lookup(session, body.invite_token, "invite")
        if invite:
            await linktokens.use_up(session, invite)
    return _token_response(request, user, status_code=201)


@router.post("/auth/login", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
async def login(
    body: Credentials,
    request: Request,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    user = await session.scalar(select(db.User).where(db.User.email == body.email.strip().lower()))
    # Always run a hash verification so timing doesn't reveal whether the email exists.
    stored_hash = user.password_hash if user is not None else DUMMY_HASH
    password_ok = await averify_password(body.password, stored_hash)
    if user is None or not password_ok:
        raise HTTPException(401, "Incorrect email or password")
    if not user.is_active:
        raise HTTPException(403, "This account has been disabled")
    if settings.require_email_verification and not user.email_verified:
        raise HTTPException(403, "Please verify your email address first. Check your inbox for the link.")
    return _token_response(request, user)


# ---- email verification and password reset ---------------------------------
VERIFY_NOTICE = "If this address can be registered, we have sent a verification link. Check your inbox."
RESET_NOTICE = "If an account exists for that address, we have sent a password reset link."


def _acknowledge(message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=202)


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _may_send_email(app, email: str, client: str) -> bool:
    """Limits links per hour so the app can't be used to spam an inbox, without letting a stranger use up
    an address's quota: each client gets 3 per address, and the address as a whole gets 10."""
    try:
        app.state.email_pair_limiter.check(f"{client}|{email}")
        app.state.email_limiter.check(email)
    except HTTPException:
        return False
    return True


async def _send_verification(app, user_id: str, email: str, client: str) -> None:
    settings: Settings = app.state.settings
    if not _may_send_email(app, email, client):
        return
    async with app.state.sessionmaker() as session:
        token = await linktokens.issue(
            session, "verify", user_id, timedelta(hours=settings.verify_expire_hours), extra=email
        )
    link = f"{settings.app_base_url.rstrip('/')}/?verify={token}"
    await app.state.mailer.send(
        email,
        f"Verify your email for {settings.app_name}",
        f"Open this link to verify your email address and sign in:\n\n{link}\n\n"
        f"It works for {settings.verify_expire_hours} hours. If you did not sign up, ignore this email.",
    )


async def _send_reset(app, user_id: str, email: str, password_hash: str, client: str) -> None:
    settings: Settings = app.state.settings
    if not _may_send_email(app, email, client):
        return
    async with app.state.sessionmaker() as session:
        token = await linktokens.issue(
            session,
            "reset",
            user_id,
            timedelta(minutes=settings.reset_expire_minutes),
            extra=linktokens.password_fingerprint(password_hash),
        )
    link = f"{settings.app_base_url.rstrip('/')}/?reset={token}"
    await app.state.mailer.send(
        email,
        f"Reset your password for {settings.app_name}",
        f"Open this link to choose a new password:\n\n{link}\n\n"
        f"It works once, for {settings.reset_expire_minutes} minutes. If you did not ask for this, ignore this email.",
    )


@router.get("/auth/invite", dependencies=[Depends(auth_rate_limit)])
async def invite_details(token: str = Query(max_length=200), session: AsyncSession = Depends(get_session)):
    """Which address an invitation is for, so the sign-up form can fill it in."""
    record = await linktokens.lookup(session, token, "invite")
    if record is None:
        raise HTTPException(404, "This invitation is invalid or has expired")
    return {"email": record.subject}


@router.post("/auth/verify-email", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
async def verify_email(
    body: TokenRequest, request: Request, session: AsyncSession = Depends(get_session)
):
    """Confirm an email address from the emailed link; signs the user in."""
    record = await linktokens.lookup(session, body.token, "verify")
    user = await session.get(db.User, record.subject) if record else None
    if user is None or record is None or user.email != record.extra:
        raise HTTPException(400, "This verification link is invalid or has expired")
    if not user.is_active:
        raise HTTPException(403, "This account has been disabled")
    user.email_verified = True
    await session.commit()
    await linktokens.use_up(session, record)
    return _token_response(request, user)


@router.post("/auth/resend-verification", dependencies=[Depends(auth_rate_limit)])
async def resend_verification(
    body: EmailRequest,
    request: Request,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    user = await session.scalar(select(db.User).where(db.User.email == body.email.strip().lower()))
    if user is not None and user.is_active and not user.email_verified and settings.require_email_verification:
        background.add_task(_send_verification, request.app, user.id, user.email, _client(request))
    return _acknowledge(VERIFY_NOTICE)


@router.post("/auth/forgot-password", dependencies=[Depends(auth_rate_limit)])
async def forgot_password(
    body: EmailRequest,
    request: Request,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    """Always answers the same, so it can't be used to find out which emails have accounts."""
    user = await session.scalar(select(db.User).where(db.User.email == body.email.strip().lower()))
    if user is not None and user.is_active:
        background.add_task(_send_reset, request.app, user.id, user.email, user.password_hash, _client(request))
    return _acknowledge(RESET_NOTICE)


@router.post("/auth/reset-password", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
async def reset_password(
    body: ResetConfirm, request: Request, session: AsyncSession = Depends(get_session)
):
    """Choose a new password with the emailed link. The link works once; every other sign-in ends."""
    record = await linktokens.lookup(session, body.token, "reset")
    user = await session.get(db.User, record.subject) if record else None
    if user is None or record is None or record.extra != linktokens.password_fingerprint(user.password_hash):
        raise HTTPException(400, "This reset link is invalid, has expired, or was already used")
    if not user.is_active:
        raise HTTPException(403, "This account has been disabled")
    user.password_hash = await ahash_password(body.new_password)
    user.session_version += 1
    user.email_verified = True  # they just proved they control the inbox
    await session.commit()
    await linktokens.use_up(session, record)
    logger.info("User %s reset their password by email", user.email)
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
    if not await averify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Your current password is incorrect")
    if body.new_password == body.current_password:
        raise HTTPException(400, "Choose a password different from your current one")
    stored = await session.get(db.User, user.id)
    assert stored is not None
    stored.password_hash = await ahash_password(body.new_password)
    stored.session_version += 1  # ends every other sign-in; the token below belongs to the new version
    await session.commit()
    logger.info("User %s changed their password", stored.email)
    return _token_response(request, stored)


@router.post("/auth/logout-all", status_code=204)
async def sign_out_everywhere(
    response: Response, user: db.User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    """End every sign-in of this account, including the current one (lost or shared devices)."""
    stored = await session.get(db.User, user.id)
    assert stored is not None
    stored.session_version += 1
    await session.commit()
    response.delete_cookie(SESSION_COOKIE, path="/api")
    logger.info("User %s signed out everywhere", stored.email)


@router.get("/auth/me", response_model=UserOut)
async def me(user: db.User = Depends(current_user)):
    return user


@router.get("/suggestions", response_model=list[str])
async def suggestions(_user: db.User = Depends(current_user), settings: Settings = Depends(get_settings)):
    """Example questions for an empty chat. Signed-in only: they can hint at what the documents cover."""
    return settings.suggested_questions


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
    await _enforce_index_budget(session, user, settings)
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
            try:
                with path.open("rb") as spooled:
                    validate_upload(name, spooled)  # does the content match the name? is it a zip bomb?
            except UnsupportedFileError as exc:
                raise HTTPException(415, str(exc)) from exc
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


def _begin_chat(request: Request, user: db.User, settings: Settings) -> None:
    """Allow only a few questions per user at once. Entries expire, so a dropped connection can't lock anyone out."""
    cap = settings.max_concurrent_chats_per_user
    active = request.app.state.chat_active
    now = time.monotonic()
    running = [t for t in active.get(user.id, []) if now - t < 300]
    if cap and len(running) >= cap:
        active[user.id] = running
        raise HTTPException(429, "You already have questions being answered. Wait for one to finish.")
    active[user.id] = [*running, now]


def _end_chat(request: Request, user: db.User) -> None:
    running = request.app.state.chat_active.get(user.id, [])
    if running:
        running.pop(0)


async def _enforce_index_budget(session: AsyncSession, user: db.User, settings: Settings) -> None:
    budget = settings.daily_indexed_chunks_per_user
    if budget and await services.chunks_indexed_today(session, user.id) >= budget:
        raise HTTPException(429, "You have reached today's indexing limit. It resets at midnight UTC.")


async def _check_conversation(session: AsyncSession, conversation_id: str | None, user: db.User) -> None:
    if conversation_id:
        conversation = await session.get(db.Conversation, conversation_id)
        if conversation is None or conversation.user_id != user.id:
            raise HTTPException(404, "Conversation not found")


@router.post("/chat", response_model=ChatResponse, dependencies=[Depends(chat_rate_limit)])
async def chat(
    body: ChatRequest,
    request: Request,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
    agent: RAGAgent = Depends(get_agent),
    settings: Settings = Depends(get_settings),
):
    await _check_conversation(session, body.conversation_id, user)
    await _enforce_token_budget(session, user, settings)
    _begin_chat(request, user, settings)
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
    finally:
        _end_chat(request, user)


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
    _begin_chat(request, user, settings)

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
            finally:
                _end_chat(request, user)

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


@router.put("/messages/{message_id}/feedback", response_model=FeedbackOut, dependencies=[Depends(feedback_rate_limit)])
async def rate_answer(
    message_id: str,
    body: Feedback,
    user: db.User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    """Thumbs up or down on one of your own answers; ``null`` takes the rating back."""
    message = await session.scalar(
        select(db.Message)
        .join(db.Conversation, db.Message.conversation_id == db.Conversation.id)
        .where(db.Message.id == message_id, db.Conversation.user_id == user.id, db.Message.role == "assistant")
    )
    if message is None:
        raise HTTPException(404, "Answer not found")
    message.rating = body.rating
    message.rated_at = datetime.now(UTC) if body.rating else None
    await session.commit()
    return FeedbackOut(message_id=message.id, rating=message.rating)
