"""LabAid staff accounts: super admins inviting, deactivating and reactivating each other.

A super admin normally belongs to no lab (``lab_id`` is NULL) and can see and support every lab,
so the list is small and every change is written to ``platform_audit_log`` with the
change itself. Nobody can deactivate their own account, which also means the platform
can never be left without an active super admin: whoever is acting stays active.
"""

import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.security import generate_invite_token, hash_password
from app.models.models import PlatformAuditLog, User, UserRole
from app.services import lab_seat_service

INVITE_HOURS = 24


class SuperAdminError(Exception):
    """A request the rules refuse; the message is shown to the super admin as is."""

    def __init__(self, message: str, status_code: int = 400):
        """Keep the HTTP status the router should answer with alongside the message."""
        super().__init__(message)
        self.status_code = status_code


def _super_admins(db: Session):
    """Query for super admins only, so these actions can never reach a lab's users."""
    return db.query(User).filter(User.role == UserRole.SUPER_ADMIN)


def list_super_admins(db: Session) -> list[User]:
    """Every super admin, active or not, oldest first."""
    return _super_admins(db).order_by(User.created_at, User.email).all()


def _record(db: Session, actor: User, action: str, target: User, note: str) -> None:
    """Add the platform audit row; the caller commits it with the change."""
    db.add(PlatformAuditLog(actor_id=actor.id, action=action, target_user_id=target.id, note=note))


def _issue_invite(user: User) -> str:
    """Give the account a fresh 24-hour set-password token and return it."""
    token = generate_invite_token()
    user.invite_token = token
    user.invite_token_expires_at = datetime.now(timezone.utc) + timedelta(hours=INVITE_HOURS)
    return token


def invite_super_admin(db: Session, actor: User, email: str, full_name: str) -> tuple[User, str]:
    """Create a super admin account that can't sign in until its invite link sets a password.

    An email that already has any LabAid login is refused: turning a lab member into
    platform staff would quietly hand them every lab's data, so that has to be a separate,
    deliberate account. Returns the account and its invite token; the caller commits and
    sends the email.
    """
    email = email.strip().lower()
    if lab_seat_service.find_login_user(db, email):
        raise SuperAdminError("That email already has a LabAid account.")
    user = User(
        lab_id=None,
        email=email,
        # Unguessable placeholder: the account has no usable password until the invite.
        hashed_password=hash_password(secrets.token_urlsafe(32)),
        full_name=full_name.strip(),
        role=UserRole.SUPER_ADMIN,
        must_change_password=True,
    )
    token = _issue_invite(user)
    db.add(user)
    db.flush()
    _record(db, actor, "super_admin.invited", user, f"Invited {email}")
    return user, token


def _target(db: Session, user_id: UUID) -> User:
    """Load a super admin by id, or refuse with 404 (lab users are never found here)."""
    target = _super_admins(db).filter(User.id == user_id).first()
    if not target:
        raise SuperAdminError("Super admin not found", status_code=404)
    return target


def set_active(db: Session, actor: User, user_id: UUID, active: bool) -> User:
    """Deactivate or reactivate another super admin. A deactivated one is signed out at once,
    because every request checks ``is_active``. The caller commits.
    """
    target = _target(db, user_id)
    if target.id == actor.id:
        raise SuperAdminError("You can't deactivate your own account.", status_code=403)
    if target.is_active == active:
        return target
    target.is_active = active
    _record(
        db, actor,
        "super_admin.reactivated" if active else "super_admin.deactivated",
        target,
        f"{'Reactivated' if active else 'Deactivated'} {target.email}",
    )
    return target


def resend_invite(db: Session, actor: User, user_id: UUID) -> tuple[User, str]:
    """Replace a pending super admin's invite link (the old one stops working). Refused once
    they've set a password, so this can't be used to take over a working login.
    """
    target = _target(db, user_id)
    if not target.must_change_password:
        raise SuperAdminError("They've already set a password.", status_code=409)
    if not target.is_active:
        raise SuperAdminError("Reactivate them before resending the invite.", status_code=409)
    token = _issue_invite(target)
    _record(db, actor, "super_admin.invite_resent", target, f"Resent invite to {target.email}")
    return target, token


def history(db: Session, limit: int = 50) -> list[PlatformAuditLog]:
    """The latest changes to the super admin list, newest first."""
    return (
        db.query(PlatformAuditLog)
        .order_by(PlatformAuditLog.created_at.desc())
        .limit(limit)
        .all()
    )
