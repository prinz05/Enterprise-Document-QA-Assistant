"""Short, single-use tokens for emailed links (verify email, reset password, invitations).

The token is random, so the link stays short (about 32 characters). Only its SHA-256 hash is stored, so a
database leak cannot be turned into working links. Using a link deletes it.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import db


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def password_fingerprint(password_hash: str) -> str:
    """Ties a reset link to the password it was issued for, so it stops working once the password changes."""
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


async def issue(
    session: AsyncSession, purpose: str, subject: str, lifetime: timedelta, extra: str | None = None
) -> str:
    """Create a link token. An older one for the same purpose and subject is replaced."""
    await session.execute(
        delete(db.LinkToken).where(db.LinkToken.purpose == purpose, db.LinkToken.subject == subject)
    )
    token = secrets.token_urlsafe(24)
    session.add(
        db.LinkToken(
            token_hash=_hash(token),
            purpose=purpose,
            subject=subject,
            extra=extra,
            expires_at=datetime.now(UTC) + lifetime,
        )
    )
    await session.commit()
    return token


async def lookup(session: AsyncSession, token: str, purpose: str) -> db.LinkToken | None:
    """The record for a valid, unexpired token of this purpose, else None. Does not use it up."""
    record = await session.scalar(
        select(db.LinkToken).where(db.LinkToken.token_hash == _hash(token), db.LinkToken.purpose == purpose)
    )
    if record is None:
        return None
    expires = record.expires_at if record.expires_at.tzinfo else record.expires_at.replace(tzinfo=UTC)
    if expires <= datetime.now(UTC):
        await session.delete(record)
        await session.commit()
        return None
    return record


async def use_up(session: AsyncSession, record: db.LinkToken) -> None:
    await session.delete(record)
    await session.commit()
