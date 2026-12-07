"""Admin endpoints: manage users and see document metadata.

By design admins never see other users' conversations or document text. Every action is logged
with the acting admin and the target, and shows up in the request-id-tagged logs.
"""

import asyncio
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db, linktokens
from app.api.routes import get_index, get_session, get_settings
from app.auth import ahash_password, require_admin
from app.config import Settings
from app.rag.vectorstore import VectorIndex
from app.schemas import (
    AdminStats,
    AdminUserOut,
    AdminUserUpdate,
    AuditOut,
    DocumentOut,
    InviteOut,
    InviteRequest,
    PasswordReset,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])


def _audit(session: AsyncSession, admin: db.User, action: str, target: str) -> None:
    """Record what an admin did. It is saved with the same commit as the change itself."""
    session.add(db.AuditEntry(actor=admin.email, action=action, target=target))


async def _get_user(session: AsyncSession, user_id: str) -> db.User:
    user = await session.get(db.User, user_id)
    if user is None:
        raise HTTPException(404, "User not found")
    return user


def _not_self(admin: db.User, target: db.User, action: str) -> None:
    if admin.id == target.id:
        raise HTTPException(400, f"You can't {action} your own account. Ask another admin.")


@router.post("/invites", response_model=InviteOut, status_code=201)
async def invite_user(
    body: InviteRequest,
    request: Request,
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
):
    """Create a sign-up link for one email address. It works even when open registration is off.

    With ``send_email`` the link is also mailed to the invitee. The link is returned either way, so an admin can
    pass it on by hand if mail is not configured or the mail server is down."""
    email = body.email.strip().lower()
    if await session.scalar(select(db.User.id).where(db.User.email == email)):
        raise HTTPException(409, "That email already has an account")
    token = await linktokens.issue(session, "invite", email, timedelta(hours=settings.invite_expire_hours))
    link = f"{settings.app_base_url.rstrip('/')}/?invite={token}"
    emailed = False
    if body.send_email:
        emailed = await _email_invitation(request.app, settings, admin, email, link)
    _audit(session, admin, "invited and emailed" if emailed else "invited", email)
    await session.commit()
    logger.info("ADMIN %s invited %s (emailed=%s)", admin.email, email, emailed)
    return InviteOut(email=email, link=link, expires_in_hours=settings.invite_expire_hours, emailed=emailed)


async def _email_invitation(app, settings: Settings, admin: db.User, email: str, link: str) -> bool:
    """Send the invitation. A failure never loses the invitation: the caller still has the link to hand over."""
    if settings.mail_provider == "none":
        return False
    try:
        app.state.email_limiter.check(email)  # at most 10 messages an hour to one address, whoever asks
    except HTTPException:
        logger.warning("Invitation to %s not emailed: too many messages to this address this hour", email)
        return False
    try:
        await app.state.mailer.send(
            email,
            f"You are invited to {settings.app_name}",
            f"{admin.email} invited you to {settings.app_name}.\n\n"
            f"Open this link to create your account:\n\n{link}\n\n"
            f"It works once, for {settings.invite_expire_hours} hours. "
            "If you were not expecting this, ignore this email.",
        )
    except Exception:
        logger.exception("Could not email the invitation to %s", email)
        return False
    return True


@router.get("/stats", response_model=AdminStats)
async def stats(admin: db.User = Depends(require_admin), session: AsyncSession = Depends(get_session)):
    async def count(statement) -> int:
        return int(await session.scalar(statement) or 0)

    usage = (
        await session.execute(
            select(
                func.coalesce(func.sum(db.Message.input_tokens), 0),
                func.coalesce(func.sum(db.Message.output_tokens), 0),
                func.coalesce(func.sum(db.Message.cost_usd), 0.0),
            )
        )
    ).one()
    return AdminStats(
        users=await count(select(func.count(db.User.id))),
        active_users=await count(select(func.count(db.User.id)).where(db.User.is_active.is_(True))),
        admins=await count(select(func.count(db.User.id)).where(db.User.is_admin.is_(True))),
        documents=await count(select(func.count(db.Document.id))),
        documents_ready=await count(select(func.count(db.Document.id)).where(db.Document.status == "ready")),
        conversations=await count(select(func.count(db.Conversation.id))),
        messages=await count(select(func.count(db.Message.id))),
        input_tokens=int(usage[0]),
        output_tokens=int(usage[1]),
        cost_usd=round(float(usage[2]), 6),
        answers_rated_up=await count(select(func.count(db.Message.id)).where(db.Message.rating == "up")),
        answers_rated_down=await count(select(func.count(db.Message.id)).where(db.Message.rating == "down")),
    )


@router.get("/users", response_model=list[AdminUserOut])
async def list_users(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    docs = select(db.Document.owner_id, func.count().label("n")).group_by(db.Document.owner_id).subquery()
    convs = select(db.Conversation.user_id, func.count().label("n")).group_by(db.Conversation.user_id).subquery()
    rows = await session.execute(
        select(db.User, func.coalesce(docs.c.n, 0), func.coalesce(convs.c.n, 0))
        .outerjoin(docs, docs.c.owner_id == db.User.id)
        .outerjoin(convs, convs.c.user_id == db.User.id)
        .order_by(db.User.created_at)
        .limit(limit)
        .offset(offset)
    )
    return [
        AdminUserOut(
            id=u.id,
            email=u.email,
            is_admin=u.is_admin,
            is_active=u.is_active,
            created_at=u.created_at,
            document_count=int(d),
            conversation_count=int(c),
        )
        for u, d, c in rows.all()
    ]


@router.patch("/users/{user_id}", response_model=AdminUserOut)
async def update_user(
    user_id: str,
    body: AdminUserUpdate,
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Disable/enable an account or grant/revoke admin. Admins can't change their own flags,
    which also guarantees there is always at least one admin."""
    target = await _get_user(session, user_id)
    if body.is_active is not None and body.is_active != target.is_active:
        _not_self(admin, target, "disable" if not body.is_active else "enable")
        target.is_active = body.is_active
        _audit(session, admin, "enabled user" if body.is_active else "disabled user", target.email)
        logger.info("ADMIN %s %s user %s", admin.email, "enabled" if body.is_active else "disabled", target.email)
    if body.is_admin is not None and body.is_admin != target.is_admin:
        _not_self(admin, target, "change the admin role of")
        target.is_admin = body.is_admin
        _audit(session, admin, "granted admin to" if body.is_admin else "revoked admin from", target.email)
        verb = "granted" if body.is_admin else "revoked"
        logger.info("ADMIN %s %s admin role of %s", admin.email, verb, target.email)
    await session.commit()
    return await _user_out(session, target)


async def _user_out(session: AsyncSession, user: db.User) -> AdminUserOut:
    documents = await session.scalar(
        select(func.count()).select_from(db.Document).where(db.Document.owner_id == user.id)
    )
    conversations = await session.scalar(
        select(func.count()).select_from(db.Conversation).where(db.Conversation.user_id == user.id)
    )
    return AdminUserOut(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        is_active=user.is_active,
        created_at=user.created_at,
        document_count=int(documents or 0),
        conversation_count=int(conversations or 0),
    )


@router.post("/users/{user_id}/reset-password", status_code=204)
async def reset_password(
    user_id: str,
    body: PasswordReset,
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Set a new password for a user. Their current sign-ins stop working, so they must sign in again."""
    target = await _get_user(session, user_id)
    target.password_hash = await ahash_password(body.password)
    target.session_version += 1  # ends the user's current sign-ins
    _audit(session, admin, "reset password of", target.email)
    await session.commit()
    logger.info("ADMIN %s reset the password of %s", admin.email, target.email)


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(
    user_id: str,
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
):
    """Delete an account with all its documents (and their vectors) and conversations."""
    target = await _get_user(session, user_id)
    _not_self(admin, target, "delete")
    document_ids = (await session.scalars(select(db.Document.id).where(db.Document.owner_id == target.id))).all()
    for document_id in document_ids:  # vectors first, as in a normal document delete
        await asyncio.to_thread(index.delete_document, document_id)
    conversation_ids = select(db.Conversation.id).where(db.Conversation.user_id == target.id)
    await session.execute(delete(db.Message).where(db.Message.conversation_id.in_(conversation_ids)))
    await session.execute(delete(db.Conversation).where(db.Conversation.user_id == target.id))
    await session.execute(delete(db.Document).where(db.Document.owner_id == target.id))
    await session.execute(delete(db.User).where(db.User.id == target.id))
    await session.execute(delete(db.LinkToken).where(db.LinkToken.subject.in_([target.id, target.email])))
    _audit(session, admin, f"deleted user and {len(document_ids)} document(s):", target.email)
    await session.commit()
    logger.info("ADMIN %s deleted user %s and %d document(s)", admin.email, target.email, len(document_ids))


@router.get("/documents", response_model=list[DocumentOut])
async def list_documents(
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """Every document's metadata (never its text), whoever owns it."""
    rows = await session.execute(
        select(db.Document, db.User.email)
        .join(db.User, db.User.id == db.Document.owner_id)
        .order_by(db.Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    out = []
    for doc, email in rows.all():
        item = DocumentOut.model_validate(doc)
        item.owner_email = email
        out.append(item)
    return out


@router.delete("/documents/{document_id}", status_code=204)
async def delete_document(
    document_id: str,
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
    index: VectorIndex = Depends(get_index),
):
    doc = await session.get(db.Document, document_id)
    if doc is None:
        raise HTTPException(404, "Document not found")
    await asyncio.to_thread(index.delete_document, document_id)
    filename = doc.filename
    await session.delete(doc)
    _audit(session, admin, "deleted document", f"{filename} ({document_id})")
    await session.commit()
    logger.info("ADMIN %s deleted document %s (%s)", admin.email, document_id, filename)


@router.get("/audit", response_model=list[AuditOut])
async def audit_log(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    admin: db.User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """What admins have done, newest first."""
    rows = await session.scalars(select(db.AuditEntry).order_by(db.AuditEntry.at.desc()).limit(limit).offset(offset))
    return rows.all()
