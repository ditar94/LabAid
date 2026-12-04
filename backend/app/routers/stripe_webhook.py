"""Stripe webhook receiver.

Stripe calls ``POST /api/stripe/webhook`` when checkouts, invoices and
subscriptions change. Each ``_handle_*`` function updates the matching lab,
mostly through ``stripe_service.apply_subscription_status``.
"""

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

import stripe
from stripe._error import SignatureVerificationError
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.middleware.auth import require_role
from app.core.cache import suspension_cache
from app.models.models import BillingStatus, Lab, StripeEvent, User, UserRole
from app.services import lab_seat_service
from app.services.audit import log_audit
from app.services.sso_service import include_sso_with_enterprise
from app.services.stripe_service import (
    apply_subscription_status, effective_status, get_stripe_client, invoice_footer,
    _get_item_period, _resolve_plan_tier, _get_subscription_item_and_price,
)

logger = logging.getLogger("labaid")

router = APIRouter(prefix="/api/stripe", tags=["stripe"])


@router.post("/webhook", status_code=200)
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    """Verify, de-duplicate and dispatch one Stripe event.

    The signature check is the only authentication, since Stripe can't send
    a user token. Stripe delivers events at least once, so each event id is
    recorded in ``StripeEvent``, whose unique constraint also catches two
    deliveries racing each other. If a handler fails, the whole transaction,
    including that record, is rolled back and a 500 is returned, so Stripe's
    retry gets processed instead of being skipped as a duplicate.
    """
    if not settings.STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=500, detail="Stripe webhook not configured")

    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")
    if not sig_header:
        raise HTTPException(status_code=400, detail="Missing stripe-signature header")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, settings.STRIPE_WEBHOOK_SECRET)
    except SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Invalid signature")
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid payload")

    try:
        existing = db.query(StripeEvent).filter(
            StripeEvent.stripe_event_id == event["id"]
        ).first()
        if existing:
            return {"status": "already_processed"}

        db.add(StripeEvent(stripe_event_id=event["id"], event_type=event["type"]))
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            return {"status": "already_processed"}

        event_type = event["type"]
        data = event["data"]["object"]

        if event_type == "checkout.session.completed":
            _handle_checkout_completed(db, data)
        elif event_type == "checkout.session.async_payment_succeeded":
            _handle_checkout_completed(db, data)
        elif event_type == "checkout.session.async_payment_failed":
            _handle_async_payment_failed(db, data)
        elif event_type in ("invoice.paid", "invoice.payment_succeeded"):
            _handle_invoice_paid(db, data)
        elif event_type == "invoice.payment_failed":
            _handle_invoice_payment_failed(db, data)
        elif event_type == "invoice.overdue":
            _handle_invoice_payment_failed(db, data)
        elif event_type == "invoice.marked_uncollectible":
            _handle_invoice_uncollectible(db, data)
        elif event_type == "invoice.created":
            _handle_invoice_created(db, data)
        elif event_type == "invoice.sent":
            _handle_invoice_sent(db, data)
        elif event_type == "invoice.upcoming":
            _handle_invoice_upcoming(db, data)
        elif event_type == "customer.subscription.created":
            _handle_subscription_created(db, data)
        elif event_type == "customer.subscription.updated":
            _handle_subscription_updated(db, data)
        elif event_type == "customer.subscription.deleted":
            _handle_subscription_deleted(db, data)
        elif event_type == "customer.subscription.trial_will_end":
            _handle_trial_will_end(db, data)
        elif event_type == "charge.dispute.created":
            _handle_dispute_created(db, data)
        elif event_type == "customer.updated":
            _handle_customer_updated(db, data)
        else:
            logger.info("Unhandled Stripe event: %s", event_type)

        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Error processing Stripe webhook: %s (event: %s)", event["type"], event["id"])
        return JSONResponse(status_code=500, content={"status": "error"})

    return {"status": "ok"}


def _find_lab_by_customer(db: Session, customer_id: str) -> Lab | None:
    """The lab whose Stripe customer sent this event, or None for a customer LabAid doesn't know."""
    return db.query(Lab).filter(Lab.stripe_customer_id == customer_id).first()


def _invoice_subscription_id(invoice: dict) -> str | None:
    """Return the subscription an invoice bills, or None for a one-off invoice.

    Since Stripe API version 2025-03-31 the id lives under
    ``parent.subscription_details``; the top-level ``subscription`` field is
    gone. The fallback keeps events sent with an older API version working.
    """
    details = (invoice.get("parent") or {}).get("subscription_details") or {}
    return details.get("subscription") or invoice.get("subscription")


def _lab_for_invoice(db: Session, invoice: dict) -> tuple[Lab, str] | None:
    """Return the lab and subscription id when an invoice bills the lab's current subscription.

    Invoices from a replaced subscription (an old trial, a cancelled plan) or
    one-off invoices must not change the lab's billing state. The
    ``customer.subscription.*`` events set the current subscription.
    """
    customer_id = invoice.get("customer")
    lab = _find_lab_by_customer(db, customer_id) if customer_id else None
    subscription_id = _invoice_subscription_id(invoice)
    if not lab or not subscription_id or subscription_id != lab.stripe_subscription_id:
        return None
    return lab, subscription_id


def _handle_checkout_completed(db: Session, session: dict) -> None:
    """Activate the lab Checkout was for, and cancel the trial subscription the new paid one replaces."""
    lab_id = session.get("client_reference_id")
    customer_id = session.get("customer")
    subscription_id = session.get("subscription")

    if not lab_id:
        logger.warning("checkout.session.completed missing client_reference_id")
        return

    lab = db.query(Lab).filter(Lab.id == UUID(lab_id)).first()
    if not lab:
        logger.warning("checkout.session.completed: lab %s not found", lab_id)
        return

    lab.stripe_customer_id = customer_id
    if session.get("customer_details", {}).get("email"):
        lab.billing_email = session["customer_details"]["email"]

    # Cancel old trial subscription if this checkout replaces it
    metadata = session.get("metadata") or {}
    old_trial_sub = metadata.get("cancel_trial_subscription")
    if old_trial_sub:
        try:
            client = get_stripe_client()
            client.subscriptions.cancel(old_trial_sub)
            logger.info("Cancelled old trial subscription %s for lab %s", old_trial_sub, lab.id)
        except Exception:
            logger.warning("Failed to cancel old trial subscription %s for lab %s", old_trial_sub, lab.id)

    # Subscription mode: fetch actual subscription status
    status = "active"
    period_end = None
    if subscription_id and settings.STRIPE_SECRET_KEY:
        try:
            client = get_stripe_client()
            sub = client.subscriptions.retrieve(subscription_id)
            status = effective_status(sub) or "active"
            _, period_end = _get_item_period(sub)
        except Exception:
            logger.warning("Could not fetch subscription %s, defaulting to active", subscription_id)

    apply_subscription_status(db, lab, status, subscription_id=subscription_id, current_period_end=period_end)


def _handle_invoice_paid(db: Session, invoice: dict) -> None:
    """A paid invoice (card, bank, or marked paid for a check) puts the lab on the subscription's current status."""
    match = _lab_for_invoice(db, invoice)
    if not match:
        return
    lab, subscription_id = match
    status = "active"
    period_end = None
    if settings.STRIPE_SECRET_KEY:
        try:
            client = get_stripe_client()
            sub = client.subscriptions.retrieve(subscription_id)
            status = effective_status(sub) or "active"
            _, period_end = _get_item_period(sub)
        except Exception:
            logger.warning("Could not fetch subscription %s in invoice.paid handler", subscription_id)
    apply_subscription_status(db, lab, status, subscription_id=subscription_id, current_period_end=period_end)


def _handle_invoice_payment_failed(db: Session, invoice: dict) -> None:
    """A failed or overdue payment moves the lab to past due, keeping invoice labs pending until Stripe says otherwise."""
    match = _lab_for_invoice(db, invoice)
    if not match:
        return
    lab, subscription_id = match
    status = "past_due"
    if settings.STRIPE_SECRET_KEY:
        try:
            client = get_stripe_client()
            sub = client.subscriptions.retrieve(subscription_id)
            status = effective_status(sub) or "past_due"
        except Exception:
            logger.warning("Could not fetch subscription %s in invoice.payment_failed handler", subscription_id)
    preserve_invoice_pending = (
        lab.billing_status == BillingStatus.INVOICE_PENDING.value
        and status == "active"
    )
    apply_subscription_status(db, lab, status, subscription_id=subscription_id)
    if preserve_invoice_pending:
        lab.billing_status = BillingStatus.INVOICE_PENDING.value


def _handle_async_payment_failed(db: Session, session: dict) -> None:
    """F1: Fetch subscription status on async payment failure (e.g. ACH) for faster sync."""
    subscription_id = session.get("subscription")
    customer_id = session.get("customer")
    if not subscription_id or not customer_id:
        logger.warning("Async payment failed for session %s", session.get("id"))
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    status = "past_due"
    if settings.STRIPE_SECRET_KEY:
        try:
            client = get_stripe_client()
            sub = client.subscriptions.retrieve(subscription_id)
            status = effective_status(sub) or "past_due"
        except Exception:
            logger.warning("Could not fetch subscription %s in async_payment_failed handler", subscription_id)
    apply_subscription_status(db, lab, status, subscription_id=subscription_id)


def _handle_invoice_uncollectible(db: Session, invoice: dict) -> None:
    """F2: Uncollectible = terminal state. Fall back to 'canceled' if Stripe API unreachable."""
    match = _lab_for_invoice(db, invoice)
    if not match:
        return
    lab, subscription_id = match
    status = "canceled"
    if settings.STRIPE_SECRET_KEY:
        try:
            client = get_stripe_client()
            sub = client.subscriptions.retrieve(subscription_id)
            status = effective_status(sub) or "canceled"
        except Exception:
            logger.warning("Could not fetch subscription %s in invoice.marked_uncollectible handler", subscription_id)
    apply_subscription_status(db, lab, status, subscription_id=subscription_id, cancellation_reason="invoice_uncollectible")


def _handle_invoice_upcoming(db: Session, invoice: dict) -> None:
    """F4: Log upcoming renewal for audit trail."""
    customer_id = invoice.get("customer")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    lab_admin = db.query(User).filter(
        User.lab_id == lab.id,
        User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
    ).first()
    if lab_admin:
        log_audit(
            db,
            lab_id=lab.id,
            user_id=lab_admin.id,
            action="lab.subscription_renewing",
            entity_type="lab",
            entity_id=lab.id,
            note="Subscription renews in ~3 days",
        )
    logger.info("Subscription renewing soon for lab %s", lab.id)


def _handle_invoice_created(db: Session, invoice: dict) -> None:
    """Put the current footer on an invoice lab's new invoice while it is still a draft.

    Stripe creates renewal invoices itself, so this is how they get the
    check-mailing instructions, including an address configured after the
    lab started invoice billing. Best-effort: Stripe finalizes the draft
    about an hour later either way, and invoices LabAid creates itself are
    already handled by ``_finalize_latest_invoice``.
    """
    if invoice.get("collection_method") != "send_invoice" or invoice.get("status") != "draft":
        return
    if not settings.STRIPE_SECRET_KEY or not _lab_for_invoice(db, invoice):
        return
    try:
        get_stripe_client().invoices.update(invoice["id"], params={"footer": invoice_footer()})
    except Exception:
        logger.warning("Could not set footer on invoice %s", invoice.get("id"))


def _handle_invoice_sent(db: Session, invoice: dict) -> None:
    """Mark an active invoice-billed lab as awaiting payment when its renewal invoice goes out.

    Stripe sends this event again for every payment reminder on an overdue
    invoice, so only an active lab moves: a reminder must not clear
    ``past_due`` or reopen a cancelled lab. New invoice subscriptions are
    already set to ``invoice_pending`` by the endpoint that creates them.
    """
    match = _lab_for_invoice(db, invoice)
    if not match:
        return
    lab, _ = match
    if lab.billing_status == BillingStatus.ACTIVE.value:
        old_status = lab.billing_status
        lab.billing_status = BillingStatus.INVOICE_PENDING.value
        lab.billing_updated_at = datetime.now(timezone.utc)
        suspension_cache.pop(str(lab.id), None)
        lab_admin = db.query(User).filter(
            User.lab_id == lab.id,
            User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
        ).first()
        if lab_admin:
            log_audit(
                db, lab_id=lab.id, user_id=lab_admin.id,
                action="lab.billing_updated", entity_type="lab", entity_id=lab.id,
                note=f"Stripe: {old_status} → {BillingStatus.INVOICE_PENDING.value}",
            )


def _fetch_current_subscription(subscription: dict) -> dict:
    """Fetch live subscription status from Stripe to avoid stale retried event data."""
    if not settings.STRIPE_SECRET_KEY:
        return {**subscription, "status": effective_status(subscription)}
    try:
        client = get_stripe_client()
        sub = client.subscriptions.retrieve(subscription["id"])
        _, period_end = _get_item_period(sub)
        _, price_id = _get_subscription_item_and_price(sub)
        return {
            "id": sub.id,
            "status": effective_status(sub),
            "customer": sub.customer if isinstance(sub.customer, str) else sub.customer.id,
            "current_period_end": period_end,
            "trial_end": sub.trial_end,
            "cancel_at_period_end": sub.cancel_at_period_end,
            "cancellation_details": {
                "reason": getattr(sub.cancellation_details, "reason", None),
            } if sub.cancellation_details else None,
            "price_id": price_id,
        }
    except Exception:
        logger.warning("Could not fetch subscription %s, using event data", subscription.get("id"))
        return {**subscription, "status": effective_status(subscription)}


def _latest_invoice_paid(subscription_id: str | None) -> bool:
    """Check if the latest invoice on a subscription is paid."""
    if not subscription_id or not settings.STRIPE_SECRET_KEY:
        return False
    try:
        client = get_stripe_client()
        invoices = client.invoices.list(params={"subscription": subscription_id, "limit": 1})
        if invoices.data:
            return invoices.data[0].status == "paid"
    except Exception:
        logger.warning("Could not check latest invoice for subscription %s", subscription_id)
    return False


def _sync_plan_tier(db: Session, lab: Lab, subscription: dict) -> None:
    """Match the lab's plan tier to its Stripe price, then carry the change (and Enterprise SSO) to its sites."""
    price_id = subscription.get("price_id")
    if not price_id:
        return
    new_tier = _resolve_plan_tier(price_id)
    if new_tier != lab.plan_tier:
        old_tier = lab.plan_tier
        lab.plan_tier = new_tier
        lab_admin = db.query(User).filter(
            User.lab_id == lab.id,
            User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
        ).first()
        if lab_admin:
            log_audit(
                db, lab_id=lab.id, user_id=lab_admin.id,
                action="lab.plan_tier_changed", entity_type="lab", entity_id=lab.id,
                note=f"Plan tier: {old_tier} → {new_tier}",
            )
        include_sso_with_enterprise(db, lab, lab_admin.id if lab_admin else None)
        lab_seat_service.sync_sites_plan_tier(db, lab, lab_admin.id if lab_admin else None)


def _handle_subscription_created(db: Session, subscription: dict) -> None:
    """Bring the lab's billing status, period and plan in line with a new subscription.

    Re-reads the subscription from Stripe so a retried event can't apply stale data. An
    invoice-paying lab stays "invoice pending" until its first invoice is paid, even though
    Stripe already calls the subscription active.
    """
    customer_id = subscription.get("customer")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    subscription = _fetch_current_subscription(subscription)
    preserve_invoice_pending = (
        lab.billing_status == BillingStatus.INVOICE_PENDING.value
        and subscription["status"] == "active"
        and not _latest_invoice_paid(subscription.get("id"))
    )
    apply_subscription_status(
        db, lab, subscription["status"], subscription_id=subscription["id"],
        current_period_end=subscription.get("current_period_end"),
        trial_end=subscription.get("trial_end"),
        cancel_at_period_end=subscription.get("cancel_at_period_end", False),
        cancellation_reason=_extract_cancellation_reason(subscription),
    )
    if preserve_invoice_pending:
        lab.billing_status = BillingStatus.INVOICE_PENDING.value
    _sync_plan_tier(db, lab, subscription)


def _handle_subscription_updated(db: Session, subscription: dict) -> None:
    """Same as ``_handle_subscription_created``, for plan changes, renewals and scheduled cancellations."""
    customer_id = subscription.get("customer")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    subscription = _fetch_current_subscription(subscription)
    preserve_invoice_pending = (
        lab.billing_status == BillingStatus.INVOICE_PENDING.value
        and subscription["status"] == "active"
        and not _latest_invoice_paid(subscription.get("id"))
    )
    apply_subscription_status(
        db, lab, subscription["status"], subscription_id=subscription["id"],
        current_period_end=subscription.get("current_period_end"),
        trial_end=subscription.get("trial_end"),
        cancel_at_period_end=subscription.get("cancel_at_period_end", False),
        cancellation_reason=_extract_cancellation_reason(subscription),
    )
    if preserve_invoice_pending:
        lab.billing_status = BillingStatus.INVOICE_PENDING.value
    _sync_plan_tier(db, lab, subscription)


def _extract_cancellation_reason(subscription: dict) -> str | None:
    """Turn Stripe's cancellation reason into the one LabAid shows the lab.

    Stripe gives the same reason for a trial that ran out with no card and a customer who
    cancelled, so the cancel time is compared with the trial end to tell them apart.
    """
    details = subscription.get("cancellation_details")
    if not details:
        return None
    raw = details.get("reason")
    # Detect trial expiration: Stripe reports "cancellation_requested" for both
    # user-initiated cancellations and trial expirations with missing_payment_method.
    # Distinguish by comparing canceled_at with trial_end — if the subscription was
    # cancelled at or after the trial end, it was a natural expiration.
    if raw == "cancellation_requested" and subscription.get("trial_end"):
        canceled_at = subscription.get("canceled_at") or 0
        trial_end = subscription.get("trial_end") or 0
        if canceled_at >= trial_end and trial_end > 0:
            return "trial_expired"
    reason_map = {"payment_failed": "payment_failed", "cancellation_requested": "customer_requested"}
    return reason_map.get(raw, raw)


def _handle_subscription_deleted(db: Session, subscription: dict) -> None:
    """Mark the lab cancelled when its current subscription ends.

    Ignored for an older subscription the lab has already replaced, so deleting a finished
    trial can't cancel a paying lab.
    """
    customer_id = subscription.get("customer")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    if lab.stripe_subscription_id != subscription["id"]:
        logger.info("Ignoring deletion of non-current subscription %s for lab %s", subscription["id"], lab.id)
        return
    apply_subscription_status(
        db, lab, "canceled", subscription_id=subscription["id"],
        current_period_end=subscription.get("current_period_end"),
        cancel_at_period_end=False,
        cancellation_reason=_extract_cancellation_reason(subscription),
    )


def _handle_trial_will_end(db: Session, subscription: dict) -> None:
    """Record in the lab's audit log that Stripe says the trial ends in about 3 days.

    The entry is attributed to one of the lab's admins because audit entries need a user.
    """
    customer_id = subscription.get("customer")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    lab_admin = db.query(User).filter(
        User.lab_id == lab.id,
        User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
    ).first()
    if lab_admin:
        log_audit(
            db,
            lab_id=lab.id,
            user_id=lab_admin.id,
            action="lab.trial_ending_soon",
            entity_type="lab",
            entity_id=lab.id,
            note="Stripe: trial ending in ~3 days",
        )
    logger.info("Trial will end soon for lab %s", lab.id)


def _handle_dispute_created(db: Session, dispute: dict) -> None:
    """Record a card dispute (chargeback) in the lab's audit log and the server log.

    The event carries only the charge id, so the customer is looked up from the charge to
    find the lab.
    """
    charge_ref = dispute.get("charge")
    amount = dispute.get("amount")
    reason = dispute.get("reason", "unknown")
    customer_id = None

    # M3: Webhook payloads send charge/payment_intent as string IDs, not expanded objects
    if isinstance(charge_ref, str):
        try:
            client = get_stripe_client()
            charge_obj = client.charges.retrieve(charge_ref)
            cust = charge_obj.customer
            customer_id = cust if isinstance(cust, str) else getattr(cust, "id", None)
        except Exception:
            logger.warning("charge.dispute.created: could not fetch charge %s", charge_ref)
    elif isinstance(charge_ref, dict):
        customer_id = charge_ref.get("customer")

    if not customer_id:
        logger.warning("charge.dispute.created: could not determine customer_id")
        return

    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        logger.warning("charge.dispute.created: no lab for customer %s", customer_id)
        return

    lab_admin = db.query(User).filter(
        User.lab_id == lab.id,
        User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
    ).first()
    if lab_admin:
        log_audit(
            db,
            lab_id=lab.id,
            user_id=lab_admin.id,
            action="lab.payment_disputed",
            entity_type="lab",
            entity_id=lab.id,
            note=f"Dispute: {reason}, amount: {amount}, charge: {charge_ref}",
        )
    logger.warning("Payment dispute for lab %s: reason=%s amount=%s", lab.id, reason, amount)


def _handle_customer_updated(db: Session, customer: dict) -> None:
    """Copy a billing email changed in Stripe's portal onto the lab, and audit the change."""
    customer_id = customer.get("id")
    if not customer_id:
        return
    lab = _find_lab_by_customer(db, customer_id)
    if not lab:
        return
    email = customer.get("email")
    if email and email != lab.billing_email:
        old_email = lab.billing_email
        lab.billing_email = email
        lab_admin = db.query(User).filter(
            User.lab_id == lab.id,
            User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
        ).first()
        if lab_admin:
            log_audit(
                db, lab_id=lab.id, user_id=lab_admin.id,
                action="lab.billing_email_updated",
                entity_type="lab", entity_id=lab.id,
                note=f"Stripe: billing email changed from {old_email} to {email}",
            )


@router.delete("/events/cleanup", status_code=200)
def cleanup_stripe_events(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """Delete processed-event records older than 30 days (super admin only).

    They exist only to skip duplicate deliveries, and Stripe stops retrying an event well
    before then. The internal cron route does the same job on a schedule.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    count = db.query(StripeEvent).filter(StripeEvent.processed_at < cutoff).delete()
    db.commit()
    return {"deleted": count}
