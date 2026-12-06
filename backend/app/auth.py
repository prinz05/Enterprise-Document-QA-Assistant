"""Password hashing (scrypt) and JWT bearer-token authentication."""

import asyncio
import base64
import hashlib
import hmac
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor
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

# scrypt takes tens of milliseconds of CPU. Run it in a small pool so it never freezes the event loop
# (every other request would wait), and so a flood of logins can't use every core.
_hash_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="scrypt")


async def ahash_password(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(_hash_pool, hash_password, password)


async def averify_password(password: str, stored: str) -> bool:
    return await asyncio.get_running_loop().run_in_executor(_hash_pool, verify_password, password, stored)


def resolve_jwt_secret(configured: str | None) -> str:
    if configured:
        if len(configured.encode()) < 32:
            logger.warning("JWT_SECRET is shorter than 32 bytes; use a long random value in production.")
        return configured
    logger.warning(
        "JWT_SECRET is not set: using a random secret. Users will be logged out whenever the server restarts."
    )
    return secrets.token_urlsafe(48)


def create_token(user_id: str, secret: str, expire_minutes: int, session_version: int = 0) -> str:
    """A signed sign-in token. ``sv`` is the user's session version: bumping it on the user ends every
    token issued before (password change, "sign out everywhere"), with no clock comparison involved."""
    now = datetime.now(UTC)
    payload = {"sub": user_id, "sv": session_version, "iat": now, "exp": now + timedelta(minutes=expire_minutes)}
    return jwt.encode(payload, secret, algorithm=_ALGORITHM)


def decode_token(token: str, secret: str) -> tuple[str, int] | None:
    """The (user id, session version) of a valid token, or None. Tokens without ``sv`` count as version 0."""
    try:
        payload = jwt.decode(token, secret, algorithms=[_ALGORITHM])
        if "purpose" in payload:  # invitations and other special-purpose tokens never sign anyone in
            return None
        return payload["sub"], int(payload.get("sv", 0))
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


SESSION_COOKIE = "docqa_session"
CSRF_HEADER = "x-requested-with"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


async def current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> db.User:
    """The signed-in user: from an ``Authorization: Bearer`` header (API clients) or the HttpOnly session cookie
    (the web app). A request that relies on the cookie and changes data must also carry the
    ``X-Requested-With`` header, which a page on another site cannot add, so it cannot be forged cross-site."""
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
    )
    if credentials is not None:
        token = credentials.credentials
    else:
        token = request.cookies.get(SESSION_COOKIE) or ""
        if not token:
            raise unauthorized
        if request.method not in _SAFE_METHODS and not request.headers.get(CSRF_HEADER):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing X-Requested-With header")
    decoded = decode_token(token, request.app.state.jwt_secret)
    if decoded is None:
        raise unauthorized
    user_id, session_version = decoded
    async with request.app.state.sessionmaker() as session:
        user = await session.get(db.User, user_id)
    if user is None:
        raise unauthorized
    if session_version != user.session_version:
        raise unauthorized  # signed out everywhere, or the password changed, since this sign-in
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
