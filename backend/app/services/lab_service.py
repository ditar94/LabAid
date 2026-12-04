"""Changes to the lab itself: its name, and a super admin's suspension."""

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import BillingStatus, Lab, User
from app.services.audit import log_audit, snapshot_lab


def ensure_lab_name_free(db: Session, name: str, except_lab_id=None) -> None:
    """Raise 409 if another lab already uses ``name``, ignoring case."""
    query = db.query(Lab.id).filter(func.lower(Lab.name) == name.lower())
    if except_lab_id is not None:
        query = query.filter(Lab.id != except_lab_id)
    if query.first():
        raise HTTPException(status_code=409, detail="A lab with this name already exists")


def rename_lab(db: Session, lab: Lab, new_name: str, actor: User) -> Lab:
    """Give a lab a new name, keeping lab names unique regardless of case.

    Demo labs are refused: they are handed from one visitor to the next, so a
    new name would carry over to strangers.
    """
    name = new_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Lab name is required")
    if lab.is_demo:
        raise HTTPException(status_code=403, detail="Demo labs can't be renamed")
    if name == lab.name:
        return lab
    ensure_lab_name_free(db, name, except_lab_id=lab.id)

    before = snapshot_lab(lab)
    lab.name = name
    log_audit(
        db,
        lab_id=lab.id,
        user_id=actor.id,
        action="lab.renamed",
        entity_type="lab",
        entity_id=lab.id,
        before_state=before,
        after_state=snapshot_lab(lab),
    )
    return lab


def billing_allows_access(lab: Lab) -> bool:
    """Whether the lab's billing alone lets it write.

    Stripe keeps a past-due lab writable while it retries the payment
    (see ``stripe_service._STATUS_MAP``). Labs billed outside Stripe lose
    write access as soon as an admin marks them past due.
    """
    if lab.stripe_subscription_id:
        return lab.billing_status != BillingStatus.CANCELLED.value
    return lab.billing_status not in (BillingStatus.PAST_DUE.value, BillingStatus.CANCELLED.value)


def set_admin_suspension(db: Session, lab: Lab, suspended: bool, actor: User) -> None:
    """Suspend a lab, or lift a super admin's suspension, and audit it.

    The suspension is kept apart from billing: a Stripe update can't lift
    it, and lifting it restores only the access the lab's billing allows,
    so it never reopens a cancelled lab without payment.
    """
    if lab.suspended_by_admin == suspended:
        return
    before = snapshot_lab(lab)
    lab.suspended_by_admin = suspended
    lab.is_active = not suspended and billing_allows_access(lab)
    log_audit(
        db,
        lab_id=lab.id,
        user_id=actor.id,
        action="lab.suspended" if suspended else "lab.reactivated",
        entity_type="lab",
        entity_id=lab.id,
        before_state=before,
        after_state=snapshot_lab(lab),
    )
