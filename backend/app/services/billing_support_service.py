"""Super admin billing support: the fixes a customer's billing question needs.

Every action here changes Stripe and nothing else. Stripe then sends the
webhook that updates the lab, and each action also reads the subscription
back at once (``refresh_lab_status``) so the Labs page doesn't wait for it.
Changing ``Lab.billing_status`` directly would let LabAid and Stripe drift
apart, and the next webhook or hourly reconcile would undo it anyway.

Each action checks that the Stripe object it touches belongs to the lab's
own Stripe customer, so a pasted id from another lab can't be acted on, and
writes an audit entry naming the super admin.

How each action affects future renewals:

* Marking an invoice paid (check, wire) leaves the renewal date alone.
* Moving the renewal gives free days until the new date, the only way Stripe
  moves a renewal of a running subscription. Stripe reports those days as a
  trial; ``stripe_service.effective_status`` keeps the lab Active.
* Undoing a scheduled cancellation keeps the current renewal date.
* Restarting a cancelled lab (``restart_subscription``) starts a new year
  from today, because Stripe can't revive a cancelled subscription.
* Credits come off the next invoices; refunds don't change access or dates.
"""

import time
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import BillingStatus, Lab, User
from app.services.audit import log_audit, snapshot_lab
from app.services.sso_service import include_sso_with_enterprise
from app.services.stripe_service import (
    _get_item_period,
    _resolve_billing_interval,
    _resolve_plan_tier,
    _resolve_price_id,
    _get_subscription_item_and_price,
    create_invoice_subscription,
    effective_status,
    get_stripe_client,
    get_subscription_details,
    is_paid_free_period,
    sync_subscription_status,
)

# Out-of-band payment methods a super admin can record against an invoice.
PAYMENT_METHODS = {"check": "Check", "wire": "Wire or bank transfer", "other": "Other"}

# Typos guard: no LabAid plan costs more than this, so a larger credit or a
# renewal pushed further out is almost certainly a mistake.
MAX_CREDIT_CENTS = 1_000_000
MAX_RENEWAL_PUSH = timedelta(days=366)

_INVOICE_LIMIT = 12
_PAYMENT_LIMIT = 12


class BillingSupportError(ValueError):
    """An action the lab's current billing state doesn't allow. The message is shown to the super admin."""


def _field(obj, name):
    """Read a field from an SDK object or a plain dict alike."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _customer_id(obj) -> str | None:
    """The Stripe customer id an invoice or charge belongs to, whether or not Stripe expanded it."""
    customer = _field(obj, "customer")
    return customer if isinstance(customer, str) or customer is None else _field(customer, "id")


def _require_customer(lab: Lab) -> str:
    """The lab's Stripe customer id, or a refusal the super admin can read."""
    if not lab.stripe_customer_id:
        raise BillingSupportError("This lab has no Stripe customer yet.")
    return lab.stripe_customer_id


def _require_subscription(lab: Lab):
    """The lab's live Stripe subscription, or a refusal when it has none."""
    if not lab.stripe_subscription_id:
        raise BillingSupportError("This lab has no Stripe subscription.")
    return get_stripe_client().subscriptions.retrieve(lab.stripe_subscription_id)


def _key(lab: Lab, action: str, *parts) -> str:
    """Idempotency key that dedupes a double-click but allows a deliberate retry minutes later."""
    return "_".join(["support", action, str(lab.id), *map(str, parts), str(int(time.time() // 300))])


def _dashboard_url(path: str) -> str:
    """Link to an object in the Stripe dashboard, in test mode when this server uses a test key."""
    mode = "test/" if (settings.STRIPE_SECRET_KEY or "").startswith(("sk_test", "rk_test")) else ""
    return f"https://dashboard.stripe.com/{mode}{path}"


def _audit(db: Session, lab: Lab, actor: User, action: str, before: dict, note: str) -> None:
    """Write the audit entry for a billing support action, naming the super admin who took it."""
    log_audit(
        db, lab_id=lab.id, user_id=actor.id, action=action,
        entity_type="lab", entity_id=lab.id,
        before_state=before, after_state=snapshot_lab(lab), note=note,
    )


def refresh_lab_status(db: Session, lab: Lab) -> None:
    """Read the subscription back from Stripe and apply it, as the webhook will."""
    details = get_subscription_details(lab)
    if details:
        sync_subscription_status(db, lab, details)
        if details.get("current_period_end"):
            lab.current_period_end = datetime.fromtimestamp(details["current_period_end"], tz=timezone.utc)
        lab.cancel_at_period_end = bool(details.get("cancel_at_period_end"))


def get_overview(lab: Lab) -> dict:
    """Everything the billing panel shows: subscription, renewal, credit, invoices and payments."""
    customer_id = _require_customer(lab)
    client = get_stripe_client()
    subscription = None
    if lab.stripe_subscription_id:
        sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
        period_start, period_end = _get_item_period(sub)
        _, price_id = _get_subscription_item_and_price(sub)
        subscription = {
            "id": sub.id,
            "status": effective_status(sub),
            "stripe_status": sub.status,
            "free_days": is_paid_free_period(sub),
            "collection_method": sub.collection_method,
            "plan_tier": _resolve_plan_tier(price_id),
            "billing_interval": _resolve_billing_interval(price_id),
            "current_period_start": period_start,
            "current_period_end": period_end,
            "trial_end": sub.trial_end,
            "cancel_at_period_end": bool(sub.cancel_at_period_end),
            "dashboard_url": _dashboard_url(f"subscriptions/{sub.id}"),
        }
    customer = client.customers.retrieve(customer_id)
    invoices = client.invoices.list(params={"customer": customer_id, "limit": _INVOICE_LIMIT})
    charges = client.charges.list(params={"customer": customer_id, "limit": _PAYMENT_LIMIT})
    return {
        "subscription": subscription,
        # Stripe stores credit as a negative balance; show it as a positive amount.
        "credit_cents": max(0, -(customer.balance or 0)),
        "customer_dashboard_url": _dashboard_url(f"customers/{customer_id}"),
        "invoices": [
            {
                "id": inv.id,
                "number": inv.number,
                "status": inv.status,
                "created": inv.created,
                "due_date": inv.due_date,
                "total": inv.total,
                "amount_remaining": inv.amount_remaining,
                "hosted_invoice_url": inv.hosted_invoice_url,
                "billing_reason": inv.billing_reason,
            }
            for inv in invoices.data
        ],
        "payments": [
            {
                "id": ch.id,
                "created": ch.created,
                "amount": ch.amount,
                "amount_refunded": ch.amount_refunded,
                "status": ch.status,
                "description": ch.description,
            }
            for ch in charges.data
        ],
    }


def mark_invoice_paid(db: Session, lab: Lab, actor: User, invoice_id: str, method: str, reference: str) -> None:
    """Record a check or wire that paid an open invoice outside Stripe."""
    if method not in PAYMENT_METHODS:
        raise BillingSupportError("Choose how the invoice was paid.")
    customer_id = _require_customer(lab)
    client = get_stripe_client()
    invoice = client.invoices.retrieve(invoice_id)
    if _customer_id(invoice) != customer_id:
        raise BillingSupportError("That invoice belongs to a different customer.")
    if invoice.status != "open":
        raise BillingSupportError(f"Only an open invoice can be marked paid (this one is {invoice.status}).")
    before = snapshot_lab(lab)
    client.invoices.update(invoice_id, params={"metadata": {
        "paid_out_of_band_method": method,
        "paid_out_of_band_reference": reference,
    }})
    client.invoices.pay(
        invoice_id, params={"paid_out_of_band": True},
        options={"idempotency_key": _key(lab, "markpaid", invoice_id)},
    )
    refresh_lab_status(db, lab)
    amount = (invoice.amount_remaining or 0) / 100
    _audit(db, lab, actor, "lab.invoice_marked_paid", before,
           f"Invoice {invoice.number or invoice_id} (${amount:,.2f}) marked paid: "
           f"{PAYMENT_METHODS[method]}, reference {reference}")


def move_renewal(db: Session, lab: Lab, actor: User, renews_at: datetime) -> None:
    """Push the next renewal to a later date by giving free days until then."""
    sub = _require_subscription(lab)
    if lab.billing_status != BillingStatus.ACTIVE.value or effective_status(sub) != "active":
        raise BillingSupportError("Only a paid, active subscription can have its renewal moved.")
    if sub.cancel_at_period_end:
        raise BillingSupportError("This subscription is set to cancel. Undo the cancellation first.")
    _, period_end = _get_item_period(sub)
    current = datetime.fromtimestamp(period_end, tz=timezone.utc)
    if renews_at.tzinfo is None:
        renews_at = renews_at.replace(tzinfo=timezone.utc)
    if renews_at <= current:
        raise BillingSupportError(
            "Stripe can only move a renewal later. To bill earlier, the lab's next invoice has to be sent now."
        )
    if renews_at > current + MAX_RENEWAL_PUSH:
        raise BillingSupportError("A renewal can be pushed back by at most one year at a time.")
    before = snapshot_lab(lab)
    timestamp = int(renews_at.timestamp())
    get_stripe_client().subscriptions.update(
        lab.stripe_subscription_id,
        params={
            "trial_end": timestamp,
            "proration_behavior": "none",
            # Bill as usual when the free days end, card or invoice, instead
            # of cancelling the way signup trials do.
            "trial_settings": {"end_behavior": {"missing_payment_method": "create_invoice"}},
        },
        options={"idempotency_key": _key(lab, "renewal", timestamp)},
    )
    refresh_lab_status(db, lab)
    _audit(db, lab, actor, "lab.renewal_moved", before,
           f"Renewal moved from {current.date().isoformat()} to {renews_at.date().isoformat()} (free days, no charge)")


def resume_subscription(db: Session, lab: Lab, actor: User) -> None:
    """Undo a cancellation scheduled for the end of the period. The renewal date stays."""
    sub = _require_subscription(lab)
    if not sub.cancel_at_period_end:
        raise BillingSupportError("This subscription isn't set to cancel.")
    before = snapshot_lab(lab)
    get_stripe_client().subscriptions.update(
        lab.stripe_subscription_id, params={"cancel_at_period_end": False},
        options={"idempotency_key": _key(lab, "resume")},
    )
    refresh_lab_status(db, lab)
    _audit(db, lab, actor, "lab.subscription_resumed", before, "Scheduled cancellation undone")


def cancel_subscription(db: Session, lab: Lab, actor: User, at_period_end: bool, note: str) -> None:
    """Cancel at the end of the paid period, or now (the lab turns read-only at once)."""
    sub = _require_subscription(lab)
    if sub.status in ("canceled", "incomplete_expired"):
        raise BillingSupportError("This subscription is already cancelled.")
    before = snapshot_lab(lab)
    client = get_stripe_client()
    details = {"comment": note}
    if at_period_end:
        client.subscriptions.update(
            lab.stripe_subscription_id,
            params={"cancel_at_period_end": True, "cancellation_details": details},
            options={"idempotency_key": _key(lab, "cancel_end")},
        )
    else:
        client.subscriptions.cancel(
            lab.stripe_subscription_id, params={"cancellation_details": details},
            options={"idempotency_key": _key(lab, "cancel_now")},
        )
    refresh_lab_status(db, lab)
    when = "at the end of the period" if at_period_end else "immediately"
    _audit(db, lab, actor, "lab.subscription_cancelled_by_admin", before, f"Cancelled {when}: {note}")


def add_credit(db: Session, lab: Lab, actor: User, amount_cents: int, note: str, request_id: UUID) -> None:
    """Give account credit that Stripe takes off the lab's next invoices.

    The idempotency key is the form's ``request_id``, not the amount: two
    deliberate credits of the same amount must both reach Stripe, or the audit
    log would record a credit Stripe never made.
    """
    if not 0 < amount_cents <= MAX_CREDIT_CENTS:
        raise BillingSupportError("Enter a credit between $0.01 and $10,000.")
    customer_id = _require_customer(lab)
    before = snapshot_lab(lab)
    get_stripe_client().customers.balance_transactions.create(
        customer_id,
        params={"amount": -amount_cents, "currency": "usd", "description": note},
        options={"idempotency_key": f"support_credit_{lab.id}_{request_id}"},
    )
    _audit(db, lab, actor, "lab.credit_added", before, f"Account credit ${amount_cents / 100:,.2f}: {note}")


def refund_payment(
    db: Session, lab: Lab, actor: User, charge_id: str, amount_cents: int, note: str, request_id: UUID,
) -> None:
    """Refund all or part of a card or bank payment. Access and renewal dates don't change.

    Keyed by the form's ``request_id`` for the same reason as ``add_credit``:
    two equal partial refunds of one charge are both real.
    """
    customer_id = _require_customer(lab)
    client = get_stripe_client()
    charge = client.charges.retrieve(charge_id)
    if _customer_id(charge) != customer_id:
        raise BillingSupportError("That payment belongs to a different customer.")
    refundable = (charge.amount or 0) - (charge.amount_refunded or 0)
    if charge.status != "succeeded" or refundable <= 0:
        raise BillingSupportError("This payment has nothing left to refund.")
    if not 0 < amount_cents <= refundable:
        raise BillingSupportError(f"Enter a refund between $0.01 and ${refundable / 100:,.2f}.")
    before = snapshot_lab(lab)
    client.refunds.create(
        params={
            "charge": charge_id, "amount": amount_cents, "reason": "requested_by_customer",
            "metadata": {"note": note},
        },
        options={"idempotency_key": f"support_refund_{lab.id}_{request_id}"},
    )
    _audit(db, lab, actor, "lab.payment_refunded", before,
           f"Refunded ${amount_cents / 100:,.2f} of payment {charge_id}: {note}")


def restart_subscription(
    db: Session, lab: Lab, actor: User, plan_tier: str,
    paid_method: str | None = None, paid_reference: str | None = None,
) -> str:
    """Start a new yearly invoice subscription for a cancelled lab.

    Stripe can't revive a cancelled subscription, so the new one starts a
    year from today. Without a payment, the invoice is emailed with 30 days
    to pay and the lab can write meanwhile. When the lab already paid by
    check or wire, the invoice is recorded as paid instead of emailed.
    """
    if lab.billing_status != BillingStatus.CANCELLED.value:
        raise BillingSupportError("Only a cancelled lab can be restarted.")
    paid = paid_method is not None
    if paid and paid_method not in PAYMENT_METHODS:
        raise BillingSupportError("Choose how the lab paid.")
    if paid and not (paid_reference or "").strip():
        raise BillingSupportError("Enter the check number or transfer reference.")
    price_id = _resolve_price_id(plan_tier)
    before = snapshot_lab(lab)
    lab.cancellation_reason = None
    lab.stripe_subscription_id = None
    db.flush()
    subscription_id = create_invoice_subscription(db, lab, price_id=price_id, send=not paid)
    client = get_stripe_client()
    sub = client.subscriptions.retrieve(subscription_id)
    lab.stripe_subscription_id = subscription_id
    lab.billing_status = BillingStatus.INVOICE_PENDING.value
    lab.billing_updated_at = datetime.now(timezone.utc)
    lab.is_active = not lab.suspended_by_admin
    lab.plan_tier = plan_tier
    include_sso_with_enterprise(db, lab, actor.id)
    _, period_end = _get_item_period(sub)
    if period_end:
        lab.current_period_end = datetime.fromtimestamp(period_end, tz=timezone.utc)
    note = f"Admin restarted billing on a {plan_tier} invoice subscription"
    if paid:
        invoice_id = _field(sub, "latest_invoice")
        invoice_id = invoice_id if isinstance(invoice_id, str) else _field(invoice_id, "id")
        if not invoice_id:
            raise BillingSupportError(
                "Stripe started the subscription but made no first invoice to mark paid. "
                "Check the customer in Stripe before trying again.")
        client.invoices.update(invoice_id, params={"metadata": {
            "paid_out_of_band_method": paid_method,
            "paid_out_of_band_reference": paid_reference,
        }})
        client.invoices.pay(invoice_id, params={"paid_out_of_band": True},
                            options={"idempotency_key": _key(lab, "markpaid", invoice_id)})
        refresh_lab_status(db, lab)
        note += f", first invoice paid by {PAYMENT_METHODS[paid_method].lower()} (reference {paid_reference})"
    else:
        note += ", invoice emailed"
    log_audit(
        db, lab_id=lab.id, user_id=actor.id, action="lab.admin_subscribed",
        entity_type="lab", entity_id=lab.id,
        before_state=before, after_state=snapshot_lab(lab), note=note,
    )
    return subscription_id
