"""Scheduled jobs, called by Render cron services through ``scripts/run_internal_job.py``.

Each endpoint needs the INTERNAL_CRON_SECRET as a bearer token and is disabled when the
secret isn't set, so the public internet can't trigger them.
"""

import hmac
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.models import StripeEvent
from app.routers.demo import _run_expire_stale
from app.services.alert_digest_service import build_alert_digests
from app.services.order_email import send_order_emails
from app.services.order_service import flag_low_stock_all_labs
from app.services.spend_report_service import build_monthly_spend_emails

logger = logging.getLogger("labaid")

router = APIRouter(prefix="/api/internal", tags=["internal"])


def _verify_internal_caller(request: Request) -> None:
    """Refuse the call unless it carries the cron secret, compared in constant time so the
    secret can't be guessed byte by byte from response timing.
    """
    if not settings.INTERNAL_CRON_SECRET:
        raise HTTPException(status_code=403, detail="Internal endpoints disabled")

    auth_header = request.headers.get("authorization", "")
    if not auth_header.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing bearer token")

    token = auth_header[7:]
    if not hmac.compare_digest(token.encode(), settings.INTERNAL_CRON_SECRET.encode()):
        raise HTTPException(status_code=401, detail="Invalid token")


@router.post("/stripe-cleanup", status_code=200)
def stripe_cleanup(request: Request, db: Session = Depends(get_db)):
    """Delete processed Stripe webhook event ids older than 30 days. They're kept only to
    ignore Stripe's retries of an event already handled.
    """
    _verify_internal_caller(request)
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    count = db.query(StripeEvent).filter(StripeEvent.processed_at < cutoff).delete()
    db.commit()
    logger.info("Stripe event cleanup: deleted %d events older than 30 days", count)
    return {"deleted": count}


@router.post("/demo-expire", status_code=200)
def demo_expire(request: Request, db: Session = Depends(get_db)):
    """Reset expired demo labs and hand free slots to the waitlist.

    The demo endpoints also do this lazily, but without a schedule a
    waitlisted visitor would wait until someone else happened to request a demo.
    """
    _verify_internal_caller(request)
    result = _run_expire_stale(db)
    db.commit()
    logger.info("Demo expiry: released=%d expired=%d", result["released"], result["expired"])
    return result


@router.post("/flag-low-stock", status_code=200)
def flag_low_stock_job(request: Request, db: Session = Depends(get_db)):
    """Create order requests for stock that dropped without anyone acting.

    Opening or depleting vials flags low stock at the time, but a lot that
    expires overnight only stops counting as stock, so this sweep catches it.
    Antibodies that already have an open order are skipped, so reruns are safe.
    """
    _verify_internal_caller(request)
    emails = flag_low_stock_all_labs(db)
    send_order_emails(emails)
    logger.info("Low stock sweep: %d approver emails", len(emails))
    return {"emails": len(emails)}


# The hourly cron calls alert-digest every hour; only this hour's run sends,
# so the digest lands in the US morning (6 AM Eastern) without its own billed cron.
ALERT_DIGEST_HOUR_UTC = 11


@router.post("/alert-digest", status_code=200)
def alert_digest(request: Request, db: Session = Depends(get_db)):
    """Email each lab's supervisors the lots that are expiring soon or waiting for QC.

    Sends only during ALERT_DIGEST_HOUR_UTC. Lots are stamped as reported
    before the emails go out, so a rerun sends nothing new, and a missed day
    is caught up by the next one.
    """
    _verify_internal_caller(request)
    if datetime.now(timezone.utc).hour != ALERT_DIGEST_HOUR_UTC:
        return {"emails": 0, "skipped": "not the digest hour"}
    emails = build_alert_digests(db)
    db.commit()
    send_order_emails(emails)
    logger.info("Alert digest: %d emails", len(emails))
    return {"emails": len(emails)}


# A missed run (deploy, outage) still sends last month's report later in the
# first week; after that it waits for next month rather than arrive stale.
SPEND_EMAIL_LAST_DAY = 7


@router.post("/monthly-spend-email", status_code=200)
def monthly_spend_email(request: Request, db: Session = Depends(get_db)):
    """Email each lab's admins what the lab spent on orders last month.

    Runs in the digest hour during the first week of the month. Each lab
    records the month it was sent, so reruns send nothing new.
    """
    _verify_internal_caller(request)
    now = datetime.now(timezone.utc)
    if now.hour != ALERT_DIGEST_HOUR_UTC or now.day > SPEND_EMAIL_LAST_DAY:
        return {"emails": 0, "skipped": "not the send window"}
    emails = build_monthly_spend_emails(db, now.date())
    db.commit()
    send_order_emails(emails)
    logger.info("Monthly spend email: %d emails", len(emails))
    return {"emails": len(emails)}


_STRIPE_STATUS_MAP = {
    "active": "active", "trialing": "trial", "past_due": "past_due",
    "canceled": "cancelled", "unpaid": "cancelled",
    "incomplete": "cancelled", "incomplete_expired": "cancelled",
    "paused": "cancelled",
}


@router.post("/reconcile-subscriptions", status_code=200)
def reconcile_subscriptions(request: Request, db: Session = Depends(get_db)):
    """Bring every subscribed lab's billing status, plan and renewal date back in line with
    Stripe, in case a webhook was missed.
    """
    _verify_internal_caller(request)
    from app.models.models import Lab
    from app.services.stripe_service import apply_subscription_status, effective_status, get_stripe_client, _get_item_period

    if not settings.STRIPE_SECRET_KEY:
        return {"checked": 0, "fixed": 0, "errors": ["Stripe not configured"]}

    client = get_stripe_client()
    labs = db.query(Lab).filter(Lab.stripe_subscription_id.isnot(None)).all()
    fixed = 0
    errors = []

    for lab in labs:
        try:
            sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
            status = effective_status(sub)
            expected = _STRIPE_STATUS_MAP.get(status)
            if not expected:
                continue
            latest_inv = sub.latest_invoice if hasattr(sub, "latest_invoice") else None
            inv_paid = False
            if latest_inv and isinstance(latest_inv, str):
                try:
                    inv_obj = client.invoices.retrieve(latest_inv)
                    inv_paid = inv_obj.status == "paid"
                except Exception:
                    pass
            is_invoice_pending = lab.billing_status == "invoice_pending" and status == "active" and not inv_paid
            if lab.billing_status != expected and not is_invoice_pending:
                logger.info(
                    "Reconciliation fix: lab %s (%s) local=%s stripe=%s",
                    lab.id, lab.name, lab.billing_status, status,
                )
                _, period_end = _get_item_period(sub)
                apply_subscription_status(
                    db, lab, status, subscription_id=sub.id,
                    current_period_end=period_end,
                    trial_end=sub.trial_end,
                    cancel_at_period_end=getattr(sub, "cancel_at_period_end", False),
                )
                if is_invoice_pending:
                    lab.billing_status = "invoice_pending"
                fixed += 1
        except Exception as e:
            errors.append({"lab_id": str(lab.id), "error": str(e)})

    if fixed:
        db.commit()
    logger.info("Reconciliation complete: checked=%d fixed=%d errors=%d", len(labs), fixed, len(errors))
    result = {"checked": len(labs), "fixed": fixed, "errors": errors}
    # Every lab failing points at Stripe itself (bad key, outage), so fail the
    # cron run where Render shows it instead of reporting success.
    if labs and len(errors) == len(labs):
        return JSONResponse(status_code=502, content=result)
    return result
