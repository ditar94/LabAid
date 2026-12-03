"""Request authentication: turn the session token into the current user.

Routers depend on ``get_current_user`` or ``require_role``. Every
lab-scoped query uses ``current_user.lab_id``, which comes from the
database (or the impersonation claim), never from the request body.
"""

from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.models import Lab, User, UserRole

# auto_error=False so we can fall back to cookie auth
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

COOKIE_NAME = "__session"


def get_current_user(
    request: Request,
    bearer_token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve the request's user from the JWT, or raise 401.

    The token comes from the Authorization header if present, otherwise
    from the session cookie. The user must exist and be active. Demo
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
    if user.primary_user_id is not None:
        home = db.query(User).filter(User.id == user.primary_user_id, User.is_active.is_(True)).first()
        if home is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive",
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
    return user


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
