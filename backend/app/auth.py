"""Password hashing (scrypt) and JWT bearer-token authentication."""

import base64
import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import db

logger = logging.getLogger(__name__)

_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
_ALGORITHM = "HS256"
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    params = f"{_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}"
    return f"scrypt${params}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest_b64)
        digest = hashlib.scrypt(
            password.encode(), salt=base64.b64decode(salt_b64), dklen=len(expected), n=int(n), r=int(r), p=int(p)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# Verified against when the email is unknown, so a login takes the same time either way
# and the response doesn't reveal which emails have accounts.
DUMMY_HASH = hash_password("not-a-real-password")


def resolve_jwt_secret(configured: str | None) -> str:
    if configured:
        if len(configured.encode()) < 32:
            logger.warning("JWT_SECRET is shorter than 32 bytes; use a long random value in production.")
        return configured
    logger.warning(
        "JWT_SECRET is not set: using a random secret. Users will be logged out whenever the server restarts."
    )
    return secrets.token_urlsafe(48)


def create_token(user_id: str, secret: str, expire_minutes: int) -> str:
    now = datetime.now(UTC)
    payload = {"sub": user_id, "iat": now, "exp": now + timedelta(minutes=expire_minutes)}
    return jwt.encode(payload, secret, algorithm=_ALGORITHM)


def decode_token(token: str, secret: str) -> tuple[str, int] | None:
    """The (user id, issued-at seconds) of a valid token, or None."""
    try:
        payload = jwt.decode(token, secret, algorithms=[_ALGORITHM])
        return payload["sub"], int(payload.get("iat", 0))
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def issued_before_password_change(issued_at: int, changed_at: datetime | None) -> bool:
    """True if a token predates the user's last password change (tokens only have whole seconds)."""
    if changed_at is None:
        return False
    if changed_at.tzinfo is None:  # SQLite returns naive datetimes; they were stored as UTC
        changed_at = changed_at.replace(tzinfo=UTC)
    return issued_at < int(changed_at.timestamp())


async def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> db.User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is None:
        raise unauthorized
    decoded = decode_token(credentials.credentials, request.app.state.jwt_secret)
    if decoded is None:
        raise unauthorized
    user_id, issued_at = decoded
    async with request.app.state.sessionmaker() as session:
        user = await session.get(db.User, user_id)
    if user is None:
        raise unauthorized
    if issued_before_password_change(issued_at, user.password_changed_at):
        raise unauthorized  # the password changed since this sign-in
    if not user.is_active:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "This account has been disabled", headers={"WWW-Authenticate": "Bearer"}
        )
    return user


async def require_admin(user: db.User = Depends(current_user)) -> db.User:
    """Only admins pass; the flag is re-read from the database on every request."""
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required")
    return user
