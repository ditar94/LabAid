"""Stripe billing: customers, subscriptions, invoices and syncing their status onto labs.

Stripe is the source of truth for whether a lab has paid. Webhooks
(``routers/stripe_webhook.py``) and the read-through check in
``sync_subscription_status`` both funnel into ``apply_subscription_status``,
which maps the Stripe status onto ``Lab.billing_status`` and ``Lab.is_active``
and writes an audit entry.

Labs pay either by card (Stripe Checkout) or by invoice, which universities
often need for purchase orders and checks. Calls that create or change
billing objects pass an idempotency key. Keys that include
``int(time.time() // 300)`` dedupe double-clicks within a five-minute window
while still allowing a deliberate retry later.
"""

import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlparse
from uuid import UUID

from stripe import StripeClient
from sqlalchemy.orm import Session

from app.core.cache import suspension_cache
from app.core.config import settings
from app.models.models import BillingStatus, Lab, User, UserRole
from app.services.audit import log_audit, snapshot_lab

_client: StripeClient | None = None
_ALLOWED_ORIGINS: set[str] | None = None


def _get_allowed_origins() -> set[str]:
    """Our own site origins from CORS_ORIGINS, read once; Checkout and portal return URLs
    must use one of them.
    """
    global _ALLOWED_ORIGINS
    if _ALLOWED_ORIGINS is None:
        _ALLOWED_ORIGINS = {o.strip().rstrip("/") for o in (settings.CORS_ORIGINS or "").split(",") if o.strip()}
    return _ALLOWED_ORIGINS


def validate_redirect_url(url: str) -> str:
    """Reject redirect URLs outside our own origins, so Stripe can't be used as an open redirect."""
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    if origin not in _get_allowed_origins():
        raise ValueError("Invalid redirect URL origin")
    return url

logger = logging.getLogger("labaid")

# Stripe subscription status -> (Lab.billing_status, Lab.is_active).
# past_due keeps the lab active while Stripe retries the payment.
_STATUS_MAP = {
    "active": (BillingStatus.ACTIVE.value, True),
    "trialing": (BillingStatus.TRIAL.value, True),
    "past_due": (BillingStatus.PAST_DUE.value, True),
    "canceled": (BillingStatus.CANCELLED.value, False),
    "unpaid": (BillingStatus.CANCELLED.value, False),
    "incomplete": (BillingStatus.CANCELLED.value, False),
    "incomplete_expired": (BillingStatus.CANCELLED.value, False),
    "paused": (BillingStatus.CANCELLED.value, False),
}


def is_paid_free_period(sub) -> bool:
    """True when a paid subscription is in free days, rather than a signup trial.

    Stripe can only move a renewal later by giving free days, which it
    reports as a trial. LabAid's signup trials are set to cancel when they
    end without a card; free days on a paid plan end by invoicing instead.
    Accepts SDK objects and webhook dicts alike.
    """
    def field(obj, name):
        return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)

    if field(sub, "status") != "trialing":
        return False
    end_behavior = field(field(field(sub, "trial_settings") or {}, "end_behavior") or {}, "missing_payment_method")
    return end_behavior == "create_invoice"


def effective_status(sub) -> str | None:
    """Stripe's subscription status as LabAid should read it.

    Free days on a paid plan count as ``active``, so a paying lab whose
    renewal was pushed back isn't shown, or limited, as a trial.
    """
    if is_paid_free_period(sub):
        return "active"
    return sub.get("status") if isinstance(sub, dict) else getattr(sub, "status", None)


def _resolve_plan_tier(price_id: str | None) -> str:
    """Which LabAid plan a Stripe price is: "enterprise" for the Enterprise price, otherwise "standard"."""
    if price_id and settings.STRIPE_ENTERPRISE_PRICE_ID and price_id == settings.STRIPE_ENTERPRISE_PRICE_ID:
        return "enterprise"
    return "standard"


def _resolve_billing_interval(price_id: str | None) -> str:
    """Return "month" for the monthly Standard price and "year" for every other price."""
    if price_id and settings.STRIPE_MONTHLY_PRICE_ID and price_id == settings.STRIPE_MONTHLY_PRICE_ID:
        return "month"
    return "year"


def _resolve_price_id(plan_tier: str | None, billing_interval: str = "year") -> str:
    """Map a plan and billing interval to its Stripe price.

    Only Standard has a monthly price. Enterprise is sold yearly because its
    buyers pay by purchase order.
    """
    if plan_tier == "enterprise":
        if billing_interval == "month":
            raise ValueError("Enterprise is billed annually")
        if not settings.STRIPE_ENTERPRISE_PRICE_ID:
            raise ValueError("Enterprise billing is not configured")
        return settings.STRIPE_ENTERPRISE_PRICE_ID
    if billing_interval == "month":
        if not settings.STRIPE_MONTHLY_PRICE_ID:
            raise ValueError("Monthly billing is not configured")
        return settings.STRIPE_MONTHLY_PRICE_ID
    return settings.STRIPE_PRICE_ID


def _site_price_ids() -> set[str]:
    """Prices of the extra-site line item, which sits beside the plan item."""
    return {p for p in (settings.STRIPE_SITE_PRICE_ID, settings.STRIPE_SITE_MONTHLY_PRICE_ID) if p}


def _field(obj, name):
    """Read a field from an SDK object or a webhook dict alike."""
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _subscription_items(sub) -> list:
    """The subscription's line items. See ``_get_item_period`` for why ``sub["items"]`` is used."""
    try:
        items = sub["items"] if not isinstance(sub, dict) else sub.get("items")
    except (KeyError, TypeError):
        items = None
    if not items:
        return []
    if hasattr(items, "data"):
        return list(items.data or [])
    return list(items.get("data", [])) if isinstance(items, dict) else []


def _item_price_id(item) -> str | None:
    """Price id of a subscription item, whether Stripe gave an object or a dict."""
    price = _field(item, "price")
    return _field(price, "id") if price else None


def _get_subscription_item_and_price(sub) -> tuple[str | None, str | None]:
    """Return (item_id, price_id) of the subscription's plan item.

    A lab with sister sites also has an extra-site item; it is skipped so
    plan changes and plan lookups always act on the plan itself.
    """
    site_prices = _site_price_ids()
    for item in _subscription_items(sub):
        price_id = _item_price_id(item)
        if price_id not in site_prices:
            return _field(item, "id"), price_id
    return None, None


def _get_site_item(sub) -> tuple[str | None, str | None, int]:
    """Return (item_id, price_id, quantity) of the extra-site item, or (None, None, 0)."""
    site_prices = _site_price_ids()
    for item in _subscription_items(sub):
        price_id = _item_price_id(item)
        if price_id in site_prices:
            return _field(item, "id"), price_id, int(_field(item, "quantity") or 0)
    return None, None, 0


def site_price_id(billing_interval: str) -> str:
    """The extra-site price that matches the plan's billing interval."""
    price = settings.STRIPE_SITE_MONTHLY_PRICE_ID if billing_interval == "month" else settings.STRIPE_SITE_PRICE_ID
    if not price:
        raise ValueError("Extra-site billing is not configured")
    return price


def site_line_items(site_count: int, plan_price_id: str | None) -> list[dict]:
    """Line items to add beside the plan when a lab already pays for sister sites."""
    if site_count <= 0:
        return []
    return [{"price": site_price_id(_resolve_billing_interval(plan_price_id)), "quantity": site_count}]


def sync_site_items(lab: Lab, site_count: int) -> None:
    """Make the lab's subscription bill exactly ``site_count`` extra sites.

    A paid subscription is billed for a new site at once, prorated to its
    renewal date (``always_invoice``, like plan upgrades); a trial adds the
    item without charge so it is billed when the trial converts. Removing a
    site credits the unused time.
    """
    if not lab.stripe_subscription_id or not settings.STRIPE_SECRET_KEY:
        return
    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    item_id, price_id, quantity = _get_site_item(sub)
    if quantity == site_count:
        return
    _, plan_price = _get_subscription_item_and_price(sub)
    if site_count <= 0:
        items = [{"id": item_id, "deleted": True}]
    elif item_id:
        items = [{"id": item_id, "quantity": site_count}]
    else:
        items = [{"price": site_price_id(_resolve_billing_interval(plan_price)), "quantity": site_count}]
    trialing = _field(sub, "status") == "trialing"
    params: dict = {"items": items, "proration_behavior": "none" if trialing else "always_invoice"}
    if not trialing and _field(sub, "collection_method") == "charge_automatically":
        # A declined card refuses the new site instead of leaving the lab past due.
        params["payment_behavior"] = "error_if_incomplete"
    # No time-bucketed idempotency key: removing and re-adding a site within
    # minutes is a real change, and a reused key would silently skip it.
    client.subscriptions.update(lab.stripe_subscription_id, params=params)
    if not trialing and _field(sub, "collection_method") == "send_invoice":
        updated = client.subscriptions.retrieve(lab.stripe_subscription_id, params={"expand": ["latest_invoice"]})
        _finalize_latest_invoice(client, updated.latest_invoice, lab.id)


def get_stripe_client() -> StripeClient:
    """The shared Stripe client, pinned to the API version the code is written against
    (2026-02-25.clover), so an account-level upgrade can't change response shapes under us.
    """
    global _client
    if not settings.STRIPE_SECRET_KEY:
        raise RuntimeError("STRIPE_SECRET_KEY is not configured")
    if _client is None:
        _client = StripeClient(
            api_key=settings.STRIPE_SECRET_KEY,
            stripe_version="2026-02-25.clover",
        )
    return _client


def _get_item_period(sub) -> tuple[int | None, int | None]:
    """Extract current_period_start/end from the first subscription item.

    Stripe API 2025-03-31+ moved these fields from subscription level to item level.
    Note: sub.items collides with dict.items(), so we use sub["items"] for SDK objects.
    """
    try:
        items = sub["items"] if not isinstance(sub, dict) else sub.get("items")
    except (KeyError, TypeError):
        items = None
    if items:
        data = items.data if hasattr(items, "data") else items.get("data", []) if isinstance(items, dict) else []
        if data and len(data) > 0:
            item = data[0]
            start = getattr(item, "current_period_start", None) if not isinstance(item, dict) else item.get("current_period_start")
            end = getattr(item, "current_period_end", None) if not isinstance(item, dict) else item.get("current_period_end")
            if start or end:
                return start, end
    # Fallback to subscription-level fields for older API versions
    if isinstance(sub, dict):
        return sub.get("current_period_start"), sub.get("current_period_end")
    return getattr(sub, "current_period_start", None), getattr(sub, "current_period_end", None)


_BASE_FOOTER = "LabAid is a product of LabWorx LLC. https://labaid.io"

# Invoice labs can pay on the hosted invoice page by card or by ACH bank
# debit, which universities' accounts-payable offices often prefer. Listing
# the types on the subscription keeps card-only Checkout unaffected.
INVOICE_PAYMENT_SETTINGS = {"payment_method_types": ["card", "us_bank_account"]}


def invoice_footer() -> str:
    """Footer for invoice-billed labs.

    Check instructions appear only once ``STRIPE_CHECK_ADDRESS`` is set, so
    an invoice never asks for a check without saying where to mail it.
    """
    footer = _BASE_FOOTER
    if settings.STRIPE_CHECK_ADDRESS:
        footer += (
            "\n\nIf paying by check, please mail this invoice with your check."
            f"\nMail to: {settings.STRIPE_CHECK_ADDRESS}"
        )
    return footer


def _finalize_latest_invoice(client: StripeClient, latest_invoice, lab_id, send: bool = True) -> None:
    """Add the payment footer to a draft invoice, then finalize and email it.

    Stripe leaves invoice-billed subscription invoices as drafts for about an
    hour. Finalizing right away means the customer gets the invoice
    immediately. Each step is best-effort, because the subscription already
    exists and an admin can resend from the Stripe dashboard. ``send=False``
    finalizes without emailing, for an invoice a super admin is about to
    record as already paid.
    """
    if not latest_invoice:
        return
    if isinstance(latest_invoice, str):
        invoice_id = latest_invoice
    else:
        if latest_invoice.status != "draft":
            return
        invoice_id = latest_invoice.id
    try:
        client.invoices.update(invoice_id, params={"footer": invoice_footer()})
    except Exception:
        logger.warning("Could not set invoice footer for %s (lab %s)", invoice_id, lab_id)
    try:
        client.invoices.finalize_invoice(invoice_id)
    except Exception:
        logger.warning("Could not auto-finalize invoice %s for lab %s", invoice_id, lab_id)
        return
    if not send:
        return
    try:
        client.invoices.send_invoice(invoice_id)
    except Exception:
        logger.warning("Could not send invoice %s for lab %s", invoice_id, lab_id)


def sync_customer_lab_name(lab: Lab, old_name: str) -> None:
    """Carry a lab's new name over to its Stripe customer, best effort.

    The customer's name only follows the lab when it still holds the old lab
    name: a business name the lab entered at checkout or on the invoice form
    is what their purchasing department expects on invoices, so it stays.
    A Stripe failure is logged and never undoes the rename.
    """
    if not lab.stripe_customer_id or not settings.STRIPE_SECRET_KEY:
        return
    try:
        client = get_stripe_client()
        customer = client.customers.retrieve(lab.stripe_customer_id)
        params = {"metadata": {"lab_name": lab.name}}
        if customer.name == old_name:
            params["name"] = lab.name
        client.customers.update(lab.stripe_customer_id, params=params)
    except Exception as exc:
        logger.warning("Could not update Stripe customer name for lab %s: %s", lab.id, type(exc).__name__)


def get_or_create_customer(db: Session, lab: Lab) -> str:
    """Return the lab's Stripe customer id, creating the customer the first time."""
    if lab.stripe_customer_id:
        return lab.stripe_customer_id
    # Lock row to prevent duplicate Stripe customers on concurrent requests
    lab = db.query(Lab).filter(Lab.id == lab.id).with_for_update().first()
    if lab.stripe_customer_id:
        return lab.stripe_customer_id
    client = get_stripe_client()
    customer = client.customers.create(
        params={
            "name": lab.name,
            "email": lab.billing_email,
            "metadata": {"lab_id": str(lab.id), "lab_name": lab.name},
            "invoice_settings": {
                "footer": _BASE_FOOTER,
            },
        },
        options={"idempotency_key": f"cust_{lab.id}"},
    )
    lab.stripe_customer_id = customer.id
    db.flush()
    return customer.id


def create_checkout_session(db: Session, lab: Lab, success_url: str, cancel_url: str, price_id: str | None = None, cancel_trial_sub: str | None = None, site_count: int = 0) -> str:
    """Start a card subscription in Stripe Checkout and return its URL.

    ``cancel_trial_sub`` is stored in session metadata so the checkout webhook
    can cancel the lab's trial subscription once the paid one exists.
    """
    validate_redirect_url(success_url)
    validate_redirect_url(cancel_url)
    client = get_stripe_client()
    customer_id = get_or_create_customer(db, lab)
    params: dict = {
        "customer": customer_id,
        "client_reference_id": str(lab.id),
        "mode": "subscription",
        "currency": "usd",
        "line_items": [
            {"price": price_id or settings.STRIPE_PRICE_ID, "quantity": 1},
            *site_line_items(site_count, price_id or settings.STRIPE_PRICE_ID),
        ],
        "success_url": success_url,
        "cancel_url": cancel_url,
        "billing_address_collection": "required",
        "phone_number_collection": {"enabled": True},
        "name_collection": {"business": {"enabled": True}},
        "customer_update": {"address": "auto", "name": "auto"},
    }
    if cancel_trial_sub:
        params["metadata"] = {"cancel_trial_subscription": cancel_trial_sub}
    session = client.checkout.sessions.create(
        params=params,
        options={"idempotency_key": f"checkout_{lab.id}_{int(time.time() // 300)}"},
    )
    return session.url


def create_portal_session(lab: Lab, return_url: str) -> str:
    """Return a Stripe customer portal URL where the lab manages cards and invoices."""
    validate_redirect_url(return_url)
    if not lab.stripe_customer_id:
        raise ValueError("Lab has no Stripe customer")
    client = get_stripe_client()
    session = client.billing_portal.sessions.create(params={
        "customer": lab.stripe_customer_id,
        "return_url": return_url,
    })
    return session.url


def create_invoice_subscription(
    db: Session, lab: Lab, price_id: str | None = None, site_count: int = 0, send: bool = True,
) -> str:
    """Start an invoice-billed subscription (30 days to pay), including any extra sites, and send the first invoice.

    ``send=False`` finalizes the first invoice without emailing it.
    """
    client = get_stripe_client()
    customer_id = get_or_create_customer(db, lab)
    if lab.stripe_subscription_id and lab.billing_status not in (BillingStatus.CANCELLED.value,):
        raise ValueError("Lab already has a subscription")

    description = "LabAid Annual Subscription"
    if settings.STRIPE_CHECK_ADDRESS:
        description += f"\n\nTo pay by check, please mail to:\n{settings.STRIPE_CHECK_ADDRESS}"

    subscription = client.subscriptions.create(
        params={
            "customer": customer_id,
            "collection_method": "send_invoice",
            "days_until_due": 30,
            "payment_settings": INVOICE_PAYMENT_SETTINGS,
            "items": [
                {"price": price_id or settings.STRIPE_PRICE_ID},
                *site_line_items(site_count, price_id or settings.STRIPE_PRICE_ID),
            ],
            "description": description,
            "metadata": {"lab_id": str(lab.id), "lab_name": lab.name},
        },
        options={"idempotency_key": f"invsub_{lab.id}_{int(time.time() // 300)}"},
    )

    _finalize_latest_invoice(client, subscription.latest_invoice, lab.id, send=send)

    return subscription.id


def get_subscription_details(lab: Lab) -> dict | None:
    """Fetch live subscription state from Stripe for the billing page.

    Returns None if the lab has no subscription or Stripe can't be reached.
    A cancellation that happened when a trial ran out is reported as
    ``trial_expired`` rather than ``customer_requested``, since Stripe
    records both the same way.
    """
    if not lab.stripe_subscription_id:
        return None
    client = get_stripe_client()
    try:
        sub = client.subscriptions.retrieve(
            lab.stripe_subscription_id,
            params={"expand": ["latest_invoice"]},
        )
        latest_invoice_status = None
        if sub.latest_invoice and not isinstance(sub.latest_invoice, str):
            latest_invoice_status = sub.latest_invoice.status
        cancellation_reason = None
        if sub.cancellation_details:
            raw = getattr(sub.cancellation_details, "reason", None)
            if raw == "cancellation_requested" and sub.trial_end:
                canceled_at = getattr(sub, "canceled_at", 0) or 0
                trial_end = sub.trial_end or 0
                if canceled_at >= trial_end and trial_end > 0:
                    cancellation_reason = "trial_expired"
            if not cancellation_reason and raw:
                reason_map = {"payment_failed": "payment_failed", "cancellation_requested": "customer_requested"}
                cancellation_reason = reason_map.get(raw, raw)
        period_start, period_end = _get_item_period(sub)
        _, price_id = _get_subscription_item_and_price(sub)
        return {
            "status": effective_status(sub),
            "current_period_start": period_start,
            "current_period_end": period_end,
            "created": sub.created,
            "collection_method": sub.collection_method,
            "cancel_at_period_end": sub.cancel_at_period_end,
            "latest_invoice_status": latest_invoice_status,
            "trial_end": sub.trial_end,
            "cancellation_reason": cancellation_reason,
            "plan_tier": _resolve_plan_tier(price_id),
            "billing_interval": _resolve_billing_interval(price_id),
        }
    except Exception as e:
        logger.warning("Could not fetch subscription %s: %s", lab.stripe_subscription_id, type(e).__name__)
        return None


def create_trial_subscription(db: Session, lab: Lab, trial_days: int = 7) -> str | None:
    """Create a no-card trial subscription that Stripe cancels when the trial ends.

    Returns None on failure, so signup can continue without Stripe. The trial
    then runs on ``Lab.trial_ends_at`` alone.
    """
    try:
        customer_id = get_or_create_customer(db, lab)
        client = get_stripe_client()
        subscription = client.subscriptions.create(
            params={
                "customer": customer_id,
                "items": [{"price": settings.STRIPE_PRICE_ID}],
                "trial_period_days": trial_days,
                "trial_settings": {
                    "end_behavior": {"missing_payment_method": "cancel"},
                },
                "payment_settings": {
                    "save_default_payment_method": "on_subscription",
                },
                "metadata": {"lab_id": str(lab.id), "lab_name": lab.name},
            },
            options={"idempotency_key": f"trialsub_{lab.id}"},
        )
        lab.stripe_subscription_id = subscription.id
        if subscription.trial_end:
            lab.trial_ends_at = datetime.fromtimestamp(subscription.trial_end, tz=timezone.utc)
        db.flush()
        return subscription.id
    except Exception as e:
        logger.warning("Failed to create Stripe trial subscription for lab %s: %s", lab.id, type(e).__name__)
        return None



def convert_trial_to_invoice(db: Session, lab: Lab, price_id: str | None = None) -> str:
    """End the trial now and bill the same subscription by invoice.

    The trial item is moved to the chosen plan's price (Standard by default),
    because a trial may have started on an older or different price than the
    one the lab is buying.
    """
    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    item_id, _ = _get_subscription_item_and_price(sub)
    if not item_id:
        raise ValueError("Could not determine subscription item")
    description = "LabAid Annual Subscription"
    if settings.STRIPE_CHECK_ADDRESS:
        description += f"\n\nTo pay by check, please mail to:\n{settings.STRIPE_CHECK_ADDRESS}"
    updated_sub = client.subscriptions.update(
        lab.stripe_subscription_id,
        params={
            "items": [{"id": item_id, "price": price_id or settings.STRIPE_PRICE_ID}],
            "proration_behavior": "none",
            "collection_method": "send_invoice",
            "days_until_due": 30,
            "payment_settings": INVOICE_PAYMENT_SETTINGS,
            "trial_end": "now",
            "description": description,
            "default_payment_method": "",
            "trial_settings": {
                "end_behavior": {"missing_payment_method": "create_invoice"},
            },
        },
        options={"idempotency_key": f"trial_to_inv_{lab.id}_{int(time.time() // 300)}"},
    )

    _finalize_latest_invoice(client, updated_sub.latest_invoice, lab.id)

    return lab.stripe_subscription_id


def switch_to_invoice(lab: Lab) -> None:
    """Move a card-billed subscription to invoice billing from the next renewal.

    Monthly plans are refused: a net-30 invoice every month would overlap the
    next one, so a monthly lab switches to annual billing first.
    """
    if not lab.stripe_subscription_id:
        raise ValueError("Lab has no subscription")
    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    _, price_id = _get_subscription_item_and_price(sub)
    if _resolve_billing_interval(price_id) == "month":
        raise ValueError("Invoice billing is available on annual plans. Switch to annual billing first.")
    tier = "Enterprise" if lab.plan_tier == "enterprise" else ""
    description = f"LabAid Annual Subscription{' — ' + tier if tier else ''}"
    if settings.STRIPE_CHECK_ADDRESS:
        description += f"\n\nTo pay by check, please mail to:\n{settings.STRIPE_CHECK_ADDRESS}"
    client.subscriptions.update(
        lab.stripe_subscription_id,
        params={
            "collection_method": "send_invoice",
            "days_until_due": 30,
            "payment_settings": INVOICE_PAYMENT_SETTINGS,
            "default_payment_method": "",
            "description": description,
        },
        options={"idempotency_key": f"switch_inv_{lab.id}_{int(time.time() // 300)}"},
    )


def extend_trial(db: Session, lab: Lab, new_trial_end: datetime) -> None:
    """Move the Stripe trial end date. Labs without a Stripe subscription are skipped."""
    if not lab.stripe_subscription_id:
        return
    client = get_stripe_client()
    timestamp = int(new_trial_end.timestamp())
    client.subscriptions.update(
        lab.stripe_subscription_id,
        params={"trial_end": timestamp},
        options={"idempotency_key": f"extend_trial_{lab.id}_{timestamp}"},
    )


def sync_subscription_status(db: Session, lab: Lab, details: dict) -> bool:
    """Read-through correction: compare live Stripe status against local DB and fix mismatches.

    Returns True if a correction was made.
    """
    stripe_status = details.get("status")
    if not stripe_status:
        return False
    mapping = _STATUS_MAP.get(stripe_status)
    if not mapping:
        return False
    expected_local, _ = mapping
    if lab.billing_status == expected_local:
        return False
    # Preserve invoice_pending when Stripe says active but the invoice hasn't been paid yet
    if lab.billing_status == BillingStatus.INVOICE_PENDING.value and stripe_status == "active":
        latest_status = details.get("latest_invoice_status")
        if latest_status != "paid":
            return False
    logger.warning(
        "Read-through correction: lab %s (%s) local=%s stripe=%s, fixing",
        lab.id, lab.name, lab.billing_status, stripe_status,
        extra={
            "event": "billing_sync_correction",
            "lab_id": str(lab.id),
            "lab_name": lab.name,
            "old_status": lab.billing_status,
            "new_status": stripe_status,
        },
    )
    apply_subscription_status(
        db, lab, stripe_status,
        subscription_id=lab.stripe_subscription_id,
        current_period_end=details.get("current_period_end"),
        cancel_at_period_end=details.get("cancel_at_period_end", False),
        trial_end=details.get("trial_end"),
        cancellation_reason=details.get("cancellation_reason"),
    )
    return True


def apply_subscription_status(
    db: Session,
    lab: Lab,
    stripe_status: str,
    subscription_id: str | None = None,
    user_id: UUID | None = None,
    current_period_end: int | None = None,
    trial_end: int | None = None,
    cancel_at_period_end: bool | None = None,
    cancellation_reason: str | None = None,
) -> None:
    """Apply a Stripe subscription status to the lab and audit the change.

    Webhooks have no signed-in user, so the entry is attributed to the lab's
    first admin and marked "(system/webhook)". The suspension cache entry is
    dropped so the middleware enforces the new status on the next request
    rather than up to 60 seconds later.
    """
    mapping = _STATUS_MAP.get(stripe_status)
    if not mapping:
        logger.warning("Unknown Stripe subscription status: %s", stripe_status)
        return

    new_billing, new_active = mapping
    before = snapshot_lab(lab)
    old_status = lab.billing_status

    lab.billing_status = new_billing
    lab.billing_updated_at = datetime.now(timezone.utc)
    lab.is_active = new_active and not lab.suspended_by_admin
    if current_period_end:
        lab.current_period_end = datetime.fromtimestamp(current_period_end, tz=timezone.utc)
    if subscription_id:
        lab.stripe_subscription_id = subscription_id

    if cancel_at_period_end is not None:
        lab.cancel_at_period_end = cancel_at_period_end

    if new_billing == BillingStatus.CANCELLED.value:
        if cancellation_reason:
            lab.cancellation_reason = cancellation_reason
    else:
        lab.cancellation_reason = None

    if new_billing == BillingStatus.ACTIVE.value:
        lab.trial_ends_at = None
    elif new_billing == BillingStatus.TRIAL.value and trial_end:
        lab.trial_ends_at = datetime.fromtimestamp(trial_end, tz=timezone.utc)

    audit_user_id = user_id
    note = f"Stripe: {old_status} → {new_billing}"
    if not audit_user_id:
        lab_admin = db.query(User).filter(
            User.lab_id == lab.id,
            User.role.in_([UserRole.LAB_ADMIN, UserRole.SUPER_ADMIN]),
        ).first()
        audit_user_id = lab_admin.id if lab_admin else None
        note += " (system/webhook)"

    if audit_user_id:
        log_audit(
            db,
            lab_id=lab.id,
            user_id=audit_user_id,
            action="lab.billing_updated",
            entity_type="lab",
            entity_id=lab.id,
            before_state=before,
            after_state=snapshot_lab(lab),
            note=note,
        )

    # Invalidate suspension cache so middleware picks up new status immediately
    suspension_cache.pop(str(lab.id), None)


def switch_to_annual(lab: Lab) -> str:
    """Move a monthly card subscription to the annual Standard price now.

    Changing the interval restarts the billing period today. ``always_invoice``
    charges the annual price at once, less credit for the unused part of the
    current month, and ``error_if_incomplete`` refuses the switch if the card
    declines so a lab never lands on annual unpaid.
    """
    if not settings.STRIPE_PRICE_ID:
        raise ValueError("Annual billing is not configured")
    if not lab.stripe_subscription_id:
        raise ValueError("Lab has no subscription")
    if lab.billing_status != BillingStatus.ACTIVE.value:
        raise ValueError("Only active subscriptions can switch to annual billing")
    if lab.cancel_at_period_end:
        raise ValueError("Subscription is scheduled for cancellation. Reactivate before switching.")

    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    item_id, price_id = _get_subscription_item_and_price(sub)
    if not item_id:
        raise ValueError("Could not determine subscription item")
    if _resolve_billing_interval(price_id) != "month":
        raise ValueError("Subscription is already billed annually")

    items = [{"id": item_id, "price": settings.STRIPE_PRICE_ID}]
    site_item_id, _, site_quantity = _get_site_item(sub)
    if site_item_id:
        # Every item on a subscription shares one interval, so sites move too.
        items.append({"id": site_item_id, "price": site_price_id("year"), "quantity": site_quantity})
    client.subscriptions.update(
        lab.stripe_subscription_id,
        params={
            "items": items,
            "proration_behavior": "always_invoice",
            "payment_behavior": "error_if_incomplete",
        },
        options={"idempotency_key": f"to_annual_{lab.id}_{int(time.time() // 300)}"},
    )
    return lab.stripe_subscription_id


def preview_upgrade(lab: Lab) -> dict:
    """Preview the prorated charge for upgrading to Enterprise now. Amounts are in cents."""
    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    item_id, current_price_id = _get_subscription_item_and_price(sub)
    if not item_id:
        raise ValueError("Could not determine subscription item")

    preview = client.invoices.create_preview(
        params={
            "customer": lab.stripe_customer_id,
            "subscription": lab.stripe_subscription_id,
            "subscription_details": {
                "items": [{"id": item_id, "price": settings.STRIPE_ENTERPRISE_PRICE_ID}],
                "proration_behavior": "always_invoice",
            },
        },
    )

    proration_credit = 0
    proration_charge = 0
    for line in (preview.lines.data if preview.lines else []):
        if line.amount < 0:
            proration_credit += abs(line.amount)
        elif line.amount > 0 and "Remaining time" in (line.get("description") or ""):
            proration_charge += line.amount

    return {
        "amount_due": proration_charge - proration_credit,
        "currency": preview.currency,
        "proration_credit": proration_credit,
        "proration_charge": proration_charge,
        "current_tier": _resolve_plan_tier(current_price_id),
        "target_tier": "enterprise",
    }


def upgrade_plan(db: Session, lab: Lab, user_id: UUID) -> str:
    """Upgrade the subscription to Enterprise and bill the prorated difference now.

    ``always_invoice`` invoices the difference immediately; plain proration
    would leave it pending until the next yearly renewal. A card lab is
    charged on the spot and the upgrade is refused if the charge fails, so a
    declined card can't leave the lab on Enterprise unpaid. An invoice lab
    gets the invoice by email. ``Lab.plan_tier`` is updated by the resulting
    webhook, not here.
    """
    if not settings.STRIPE_ENTERPRISE_PRICE_ID:
        raise ValueError("Enterprise pricing is not configured")
    if not lab.stripe_subscription_id:
        raise ValueError("Lab has no subscription")
    if lab.billing_status not in (BillingStatus.ACTIVE.value, BillingStatus.INVOICE_PENDING.value):
        raise ValueError("Upgrade is only available for active subscriptions")
    if lab.plan_tier == "enterprise":
        raise ValueError("Lab is already on Enterprise")
    if lab.cancel_at_period_end:
        raise ValueError("Subscription is scheduled for cancellation. Reactivate before upgrading.")

    client = get_stripe_client()
    sub = client.subscriptions.retrieve(lab.stripe_subscription_id)
    item_id, _ = _get_subscription_item_and_price(sub)
    if not item_id:
        raise ValueError("Could not determine subscription item")

    params: dict = {
        "items": [{"id": item_id, "price": settings.STRIPE_ENTERPRISE_PRICE_ID}],
        "proration_behavior": "always_invoice",
        "metadata": {"plan_tier": "enterprise", "lab_id": str(lab.id)},
    }
    if sub.collection_method == "charge_automatically":
        params["payment_behavior"] = "error_if_incomplete"
    client.subscriptions.update(
        lab.stripe_subscription_id,
        params=params,
        options={"idempotency_key": f"upgrade_{lab.id}_enterprise_{int(time.time() // 300)}"},
    )

    # For invoice customers, finalize and send the prorated invoice
    if sub.collection_method == "send_invoice":
        updated_sub = client.subscriptions.retrieve(
            lab.stripe_subscription_id,
            params={"expand": ["latest_invoice"]},
        )
        _finalize_latest_invoice(client, updated_sub.latest_invoice, lab.id)

    return lab.stripe_subscription_id
