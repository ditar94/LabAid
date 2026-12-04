"""Super admin billing panel: look at a lab's Stripe billing and fix it through Stripe.

The actions live in ``services/billing_support_service.py``. Each one
answers with the refreshed overview so the panel shows the result at once.
"""

import logging
from collections.abc import Callable
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from stripe._error import StripeError

from app.core.cache import suspension_cache
from app.core.config import settings
from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import Lab, User, UserRole
from app.schemas import schemas
from app.services import billing_support_service as support
from app.services.billing_support_service import BillingSupportError

logger = logging.getLogger("labaid")

router = APIRouter(prefix="/api/labs/{lab_id}/billing-support", tags=["billing-support"])

super_admin = require_role(UserRole.SUPER_ADMIN)


def _lab(db: Session, lab_id: UUID) -> Lab:
    """Load the lab, or refuse when it doesn't exist or Stripe isn't configured on this server."""
    if not settings.STRIPE_SECRET_KEY:
        raise HTTPException(status_code=501, detail="Billing is not configured")
    lab = db.query(Lab).filter(Lab.id == lab_id, Lab.deleted_at.is_(None)).first()
    if not lab:
        raise HTTPException(status_code=404, detail="Lab not found")
    return lab


def _run(db: Session, lab: Lab, action: Callable[[], None]) -> dict:
    """Run one action, commit it with its audit entry, and return the new overview."""
    try:
        action()
    except BillingSupportError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except StripeError as e:
        db.rollback()
        logger.error("Stripe error in billing support for lab %s: %s", lab.id, type(e).__name__)
        raise HTTPException(status_code=502, detail=getattr(e, "user_message", None) or "Stripe refused the change")
    db.commit()
    suspension_cache.pop(str(lab.id), None)
    return _overview(lab)


def _overview(lab: Lab) -> dict:
    """Read the panel's data from Stripe, turning a refusal into the HTTP error the panel shows."""
    try:
        return support.get_overview(lab)
    except BillingSupportError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except StripeError as e:
        logger.error("Stripe error reading billing for lab %s: %s", lab.id, type(e).__name__)
        raise HTTPException(status_code=502, detail="Could not reach Stripe")


@router.get("", response_model=schemas.BillingSupportOverview)
def billing_overview(lab_id: UUID, db: Session = Depends(get_db), current_user: User = Depends(super_admin)):
    """The lab's subscription, renewal date, credit, recent invoices and payments, live from Stripe."""
    return _overview(_lab(db, lab_id))


@router.post("/mark-paid", response_model=schemas.BillingSupportOverview)
def mark_paid(
    lab_id: UUID, body: schemas.SupportMarkPaid,
    db: Session = Depends(get_db), current_user: User = Depends(super_admin),
):
    """Record a check or wire against an open invoice."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.mark_invoice_paid(
        db, lab, current_user, body.invoice_id, body.method, body.reference.strip()))


@router.post("/move-renewal", response_model=schemas.BillingSupportOverview)
def move_renewal(
    lab_id: UUID, body: schemas.SupportMoveRenewal,
    db: Session = Depends(get_db), current_user: User = Depends(super_admin),
):
    """Push the next renewal later with free days."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.move_renewal(db, lab, current_user, body.renews_at))


@router.post("/resume", response_model=schemas.BillingSupportOverview)
def resume(lab_id: UUID, db: Session = Depends(get_db), current_user: User = Depends(super_admin)):
    """Undo a cancellation scheduled for the end of the period."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.resume_subscription(db, lab, current_user))


@router.post("/cancel", response_model=schemas.BillingSupportOverview)
def cancel(
    lab_id: UUID, body: schemas.SupportCancel,
    db: Session = Depends(get_db), current_user: User = Depends(super_admin),
):
    """Cancel the subscription at the end of the period, or now."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.cancel_subscription(
        db, lab, current_user, body.at_period_end, body.note.strip()))


@router.post("/credit", response_model=schemas.BillingSupportOverview)
def credit(
    lab_id: UUID, body: schemas.SupportCredit,
    db: Session = Depends(get_db), current_user: User = Depends(super_admin),
):
    """Add account credit toward the lab's next invoices."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.add_credit(
        db, lab, current_user, body.amount_cents, body.note.strip(), body.request_id))


@router.post("/refund", response_model=schemas.BillingSupportOverview)
def refund(
    lab_id: UUID, body: schemas.SupportRefund,
    db: Session = Depends(get_db), current_user: User = Depends(super_admin),
):
    """Refund all or part of a payment."""
    lab = _lab(db, lab_id)
    return _run(db, lab, lambda: support.refund_payment(
        db, lab, current_user, body.charge_id, body.amount_cents, body.note.strip(), body.request_id))
