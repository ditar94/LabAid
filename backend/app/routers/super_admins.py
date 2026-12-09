"""Super admins screen: list, invite, deactivate and reactivate LabAid's own staff accounts.

Only super admins can call these routes. The rules live in
``services/super_admin_service.py``; this module turns them into HTTP answers and sends
the invite emails.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import User, UserRole
from app.schemas import schemas
from app.services import super_admin_service as service
from app.services.email import send_invite_email
from app.services.super_admin_service import SuperAdminError

router = APIRouter(prefix="/api/admin/super-admins", tags=["super-admins"])

super_admin = require_role(UserRole.SUPER_ADMIN)


def _out(user: User, sent: bool | None = None, link: str | None = None) -> schemas.SuperAdminOut:
    """Shape a super admin for the screen, with the result of an invite email when one was
    just sent. The set-password link is only passed back where email is off (local dev),
    never in production.
    """
    return schemas.SuperAdminOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        is_active=user.is_active,
        invite_pending=user.must_change_password,
        invite_expires_at=user.invite_token_expires_at if user.must_change_password else None,
        created_at=user.created_at,
        invite_sent=sent,
        set_password_link=link if settings.EMAIL_BACKEND == "console" else None,
    )


def _refuse(db: Session, e: SuperAdminError):
    """Undo the half-made change and answer with the rule's message."""
    db.rollback()
    raise HTTPException(status_code=e.status_code, detail=str(e))


@router.get("", response_model=list[schemas.SuperAdminOut])
def list_super_admins(db: Session = Depends(get_db), current_user: User = Depends(super_admin)):
    """Everyone who can administer LabAid itself, including pending invites."""
    return [_out(u) for u in service.list_super_admins(db)]


@router.get("/history", response_model=list[schemas.SuperAdminHistoryOut])
def super_admin_history(db: Session = Depends(get_db), current_user: User = Depends(super_admin)):
    """The latest invites, deactivations and reactivations, newest first."""
    return [
        schemas.SuperAdminHistoryOut(
            id=row.id,
            action=row.action,
            actor_name=row.actor.full_name,
            target_name=row.target_user.full_name,
            note=row.note,
            created_at=row.created_at,
        )
        for row in service.history(db)
    ]


@router.post("", response_model=schemas.SuperAdminOut, status_code=201)
def invite_super_admin(
    body: schemas.SuperAdminInvite,
    db: Session = Depends(get_db),
    current_user: User = Depends(super_admin),
):
    """Invite a new super admin by email; they set their own password from the link."""
    try:
        user, token = service.invite_super_admin(db, current_user, body.email, body.full_name)
    except SuperAdminError as e:
        _refuse(db, e)
    db.commit()
    db.refresh(user)
    sent, link = send_invite_email(user.email, user.full_name, token)
    return _out(user, sent, link)


@router.post("/{user_id}/resend-invite", response_model=schemas.SuperAdminOut)
def resend_super_admin_invite(
    user_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(super_admin),
):
    """Email a pending super admin a fresh 24-hour link."""
    try:
        user, token = service.resend_invite(db, current_user, user_id)
    except SuperAdminError as e:
        _refuse(db, e)
    db.commit()
    db.refresh(user)
    sent, link = send_invite_email(user.email, user.full_name, token)
    return _out(user, sent, link)


@router.patch("/{user_id}", response_model=schemas.SuperAdminOut)
def update_super_admin(
    user_id: UUID,
    body: schemas.SuperAdminUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(super_admin),
):
    """Deactivate or reactivate another super admin."""
    try:
        user = service.set_active(db, current_user, user_id, body.is_active)
    except SuperAdminError as e:
        _refuse(db, e)
    db.commit()
    db.refresh(user)
    return _out(user)
