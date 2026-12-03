"""Request authentication: turn the session token into the current user.

Routers depend on ``get_current_user`` or ``require_role``. Every
lab-scoped query uses ``current_user.lab_id``, which comes from the
database (or the impersonation claim), never from the request body.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.models import Lab, RevokedSession, User, UserRole

# auto_error=False so we can fall back to cookie auth
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

COOKIE_NAME = "__session"


def _aware(value: datetime) -> datetime:
    """Treat a naive datetime (SQLite in tests) as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def session_is_current(db: Session, payload: dict, login_user: User) -> bool:
    """Return True if the token's session hasn't been ended.

    A session ends when it is signed out (its ``sid`` is in
    ``revoked_sessions``), when the person's password changes or is reset
    after it began (``sessions_revoked_at`` on the login row), or once
    ``SESSION_MAX_HOURS`` have passed since sign-in. ``login_user`` is the
    row that holds the login: the home row for an extra lab seat.
    """
    sid, issued_at, auth_time = payload.get("sid"), payload.get("iat"), payload.get("auth_time")
    if not sid or issued_at is None or auth_time is None:
        return False
    signed_in = datetime.fromtimestamp(auth_time, timezone.utc)
    if datetime.now(timezone.utc) - signed_in > timedelta(hours=settings.SESSION_MAX_HOURS):
        return False
    if login_user.sessions_revoked_at is not None:
        # Whole seconds, because iat is: the session issued alongside a
        # password change (in the same second) must keep working.
        cutoff = int(_aware(login_user.sessions_revoked_at).timestamp())
        if issued_at < cutoff:
            return False
    return db.get(RevokedSession, sid) is None


def revoke_session(db: Session, payload: dict) -> None:
    """Record a signed-out session so its token is refused from now on.

    The row is kept until the session could no longer have been used anyway,
    and expired rows are pruned here so the table stays small. The caller
    commits.
    """
    sid, auth_time = payload.get("sid"), payload.get("auth_time")
    if not sid or auth_time is None or db.get(RevokedSession, sid) is not None:
        return
    now = datetime.now(timezone.utc)
    db.query(RevokedSession).filter(RevokedSession.expires_at < now).delete(synchronize_session=False)
    expires = datetime.fromtimestamp(auth_time, timezone.utc) + timedelta(hours=settings.SESSION_MAX_HOURS)
    db.add(RevokedSession(sid=sid, expires_at=expires))


def get_current_user(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the request's user from the JWT, or raise 401.

    The token comes from the Authorization header if present, otherwise
    from the session cookie. The user must exist and be active, and the
    session must not have been signed out or ended (``session_is_current``). Demo
    tokens are rejected once the demo lab has expired or been reset. For a super admin
    impersonating a lab, the returned user's ``lab_id`` is the impersonated
    lab, so every lab-scoped query in the request uses it.
    """
    token = None

    # 1. Try Authorization header first (API clients, backward compat)
    if bearer_token:
        token = bearer_token
    else:
        # 2. Fall back to HttpOnly cookie
        token = request.cookies.get(COOKIE_NAME)

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
        )
    user = db.query(User).filter(User.id == UUID(user_id), User.is_active.is_(True)).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    # An extra lab seat borrows its home row's login, so it stops working
    # once the person is deactivated in their home lab.
    login_user = user
    if user.primary_user_id is not None:
        login_user = db.query(User).filter(User.id == user.primary_user_id, User.is_active.is_(True)).first()
        if login_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
            )

    if not session_is_current(db, payload, login_user):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has ended. Please sign in again.",
        )

    # Demo sessions end when the lab expires or is reset for the next visitor
    # (which bumps demo_cycle_count), even if the JWT itself is still valid.
    if payload.get("is_demo"):
        lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
        expires = lab.demo_expires_at if lab else None
        if expires and expires.tzinfo is None:  # SQLite (tests) returns naive datetimes
            expires = expires.replace(tzinfo=timezone.utc)
        if lab and (
            (expires and expires < datetime.now(timezone.utc))
            or payload.get("demo_cycle") != (lab.demo_cycle_count or 0)
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Your demo session has expired.",
            )

    # Flag impersonation for audit trail attribution. Only honored for users who
    # are still super admins, so a token issued before a demotion can't keep
    # cross-lab access until it expires.
    if payload.get("impersonating") and user.role == UserRole.SUPER_ADMIN:
        user._is_impersonating = True
        # Override lab_id from the JWT so all lab-scoped queries use the impersonated lab
        impersonated_lab_id = payload.get("lab_id")
        if impersonated_lab_id:
            # Expunge first so SQLAlchemy won't auto-flush this change to DB
            db.expunge(user)
            user.lab_id = UUID(impersonated_lab_id)
    user._session = {"sid": payload["sid"], "auth_time": payload["auth_time"]}
    return user


def same_session(user: User) -> dict:
    """Claims that keep a new token in the request's session.

    Switching labs and starting or ending support access issue a new token
    for the same sign-in. Passing these keeps the session id, so signing out
    still ends it, and the sign-in time, so the 12-hour cap still counts
    from the original sign-in.
    """
    return dict(user._session)


def require_role(*roles: UserRole):
    """Dependency that checks if the current user has one of the required roles."""

    def checker(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{current_user.role.value}' not authorized for this action",
            )
        return current_user

    return checker
