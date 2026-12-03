"""Password hashing and JWT signing.

Sessions are stateless: the JWT is the only record of a login. It is sent
as the ``__session`` HttpOnly cookie (or a bearer header) and checked on
every request by ``app.middleware.auth.get_current_user``.
"""

import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from jwt.exceptions import PyJWTError
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash a password with bcrypt for storage."""
    return pwd_context.hash(password)


def verify_password(plain: str, hashed: str) -> bool:
    """Check a plain password against a stored bcrypt hash."""
    return pwd_context.verify(plain, hashed)


def create_access_token(data: dict, expires_minutes: int | None = None) -> str:
    """Sign a JWT carrying ``data`` plus expiry and session claims.

    Callers put the user id in ``sub`` and any session flags (such as
    ``impersonating`` or ``is_demo``) in ``data``. The token lasts
    ``ACCESS_TOKEN_EXPIRE_MINUTES`` unless ``expires_minutes`` is given.

    Every token also carries ``iat`` (issued at), ``sid`` (a session id that
    stays the same when the session is renewed, so signing out can revoke it)
    and ``auth_time`` (when the person actually signed in). A renewal passes
    the old ``sid`` and ``auth_time`` back in ``data``. Session tokens never
    outlive ``auth_time`` plus ``SESSION_MAX_HOURS``, however often they are
    renewed.
    """
    now = datetime.now(timezone.utc)
    auth_time = data.get("auth_time") or int(now.timestamp())
    expire = now + timedelta(minutes=expires_minutes or settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    if "sub" in data:
        hard_limit = datetime.fromtimestamp(auth_time, timezone.utc) + timedelta(hours=settings.SESSION_MAX_HOURS)
        expire = min(expire, hard_limit)
    to_encode = {
        **data,
        "exp": expire,
        "iat": int(now.timestamp()),
        "sid": data.get("sid") or uuid.uuid4().hex,
        "auth_time": auth_time,
    }
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def generate_temp_password() -> str:
    """Generate a cryptographically secure temporary password."""
    return secrets.token_urlsafe(12)


def generate_invite_token() -> str:
    """Generate a cryptographically secure invite token (256-bit)."""
    return secrets.token_urlsafe(32)


def decode_access_token(token: str) -> dict | None:
    """Return the token's claims, or None if the signature or expiry is invalid."""
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    except PyJWTError:
        return None
