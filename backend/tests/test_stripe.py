"""Tests for Stripe billing integration."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from stripe._error import SignatureVerificationError

from app.core.security import create_access_token, hash_password
from app.models.models import AuditLog, Lab, StripeEvent, User, UserRole
from app.services.stripe_service import (
    _resolve_billing_interval, _resolve_plan_tier, _resolve_price_id, apply_subscription_status,
    convert_trial_to_invoice, create_invoice_subscription, create_trial_subscription,
    invoice_footer, preview_upgrade, switch_to_annual, switch_to_invoice, upgrade_plan,
)


class TestApplySubscriptionStatus:
    """Mapping Stripe's subscription status (active, canceled, past_due, trialing) onto the
    lab's billing status, ignoring statuses LabAid doesn't know.
    """
    def test_active_status(self, db, lab, admin_user):
        lab.billing_status = "trial"
        lab.is_active = True
        db.commit()

        apply_subscription_status(db, lab, "active", subscription_id="sub_123")
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "active"
        assert lab.is_active is True
        assert lab.stripe_subscription_id == "sub_123"
        assert lab.trial_ends_at is None

    def test_canceled_status(self, db, lab, admin_user):
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        apply_subscription_status(db, lab, "canceled")
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "cancelled"
        assert lab.is_active is False

    def test_past_due_status(self, db, lab, admin_user):
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        apply_subscription_status(db, lab, "past_due")
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "past_due"
        assert lab.is_active is True

    def test_trialing_status(self, db, lab, admin_user):
        lab.billing_status = "active"
        db.commit()

        apply_subscription_status(db, lab, "trialing")
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "trial"
        assert lab.is_active is True

    def test_unknown_status_ignored(self, db, lab, admin_user):
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        apply_subscription_status(db, lab, "unknown_status")
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "active"
        assert lab.is_active is True


class TestWebhookEndpoint:
    """The Stripe webhook: signature checks, duplicate events, checkout, cancellation and
    invoice events in both the current and older Stripe API shapes.
    """
    def _make_event(self, event_type, data, event_id=None):
        """A minimal Stripe event wrapping `data`, with a random id unless one is given."""
        return {
            "id": event_id or f"evt_{uuid.uuid4().hex[:24]}",
            "type": event_type,
            "data": {"object": data},
        }

    @patch("app.routers.stripe_webhook.settings")
    def test_webhook_missing_signature(self, mock_settings, client, db):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        res = client.post("/api/stripe/webhook", content=b"{}")
        assert res.status_code == 400

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_webhook_invalid_signature(self, mock_settings, mock_construct, client, db):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_construct.side_effect = SignatureVerificationError("bad sig", "header")
        res = client.post(
            "/api/stripe/webhook",
            content=b"{}",
            headers={"stripe-signature": "bad_sig"},
        )
        assert res.status_code == 400

    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_checkout_completed(self, mock_settings, mock_construct, mock_get_client, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"

        mock_sub = MagicMock()
        mock_sub.status = "active"
        mock_sub.current_period_end = 1700000000
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = mock_sub
        mock_get_client.return_value = mock_client

        event = self._make_event("checkout.session.completed", {
            "client_reference_id": str(lab.id),
            "customer": "cus_test123",
            "subscription": "sub_test456",
            "mode": "subscription",
            "customer_details": {"email": "billing@lab.com"},
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.stripe_customer_id == "cus_test123"
        assert lab.stripe_subscription_id == "sub_test456"
        assert lab.billing_email == "billing@lab.com"
        assert lab.billing_status == "active"
        assert lab.is_active is True

    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_event_deduplication(self, mock_settings, mock_construct, mock_get_client, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_sub = MagicMock()
        mock_sub.status = "active"
        mock_sub.current_period_end = 1700000000
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = mock_sub
        mock_get_client.return_value = mock_client

        event_id = "evt_dedup_test"
        event = self._make_event("invoice.paid", {
            "customer": "cus_dedup",
            "subscription": "sub_dedup",
        }, event_id=event_id)
        mock_construct.return_value = event

        # Set up lab with stripe_customer_id
        lab.stripe_customer_id = "cus_dedup"
        db.commit()

        # First call processes
        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "ok"

        # Second call is deduplicated
        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200
        assert res.json()["status"] == "already_processed"

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_subscription_deleted(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_cancel"
        lab.stripe_subscription_id = "sub_cancel"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = self._make_event("customer.subscription.deleted", {
            "id": "sub_cancel",
            "customer": "cus_cancel",
            "status": "canceled",
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "cancelled"
        assert lab.is_active is False

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_invoice_payment_failed(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        mock_settings.STRIPE_SECRET_KEY = None

        lab.stripe_customer_id = "cus_pastdue"
        lab.stripe_subscription_id = "sub_pastdue"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = self._make_event("invoice.payment_failed", {
            "customer": "cus_pastdue",
            "subscription": "sub_pastdue",
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "past_due"
        assert lab.is_active is True

    @staticmethod
    def _current_api_invoice(customer_id, subscription_id):
        """Invoice payload as Stripe API 2025-03-31 and later sends it (no top-level subscription)."""
        return {
            "customer": customer_id,
            "parent": {
                "type": "subscription_details",
                "subscription_details": {"subscription": subscription_id},
            },
        }

    def _post(self, client, mock_construct, event):
        """Post an event to the webhook with signature checking mocked to accept it."""
        mock_construct.return_value = event
        return client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )

    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_invoice_paid_current_api_reactivates_lab(
        self, mock_settings, mock_construct, mock_get_client, client, db, lab, admin_user
    ):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = MagicMock(status="active")
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_renew"
        lab.stripe_subscription_id = "sub_renew"
        lab.billing_status = "past_due"
        db.commit()

        event = self._make_event("invoice.paid", self._current_api_invoice("cus_renew", "sub_renew"))
        assert self._post(client, mock_construct, event).status_code == 200

        mock_client.subscriptions.retrieve.assert_called_once_with("sub_renew")
        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.stripe_subscription_id == "sub_renew"

    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_uncollectible_invoice_current_api_follows_subscription(
        self, mock_settings, mock_construct, mock_get_client, client, db, lab, admin_user
    ):
        """An uncollectible invoice must not cancel a lab whose subscription Stripe still reports active."""
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = MagicMock(status="active")
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_uncollect"
        lab.stripe_subscription_id = "sub_uncollect"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = self._make_event(
            "invoice.marked_uncollectible", self._current_api_invoice("cus_uncollect", "sub_uncollect")
        )
        assert self._post(client, mock_construct, event).status_code == 200

        mock_client.subscriptions.retrieve.assert_called_once_with("sub_uncollect")
        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.is_active is True

    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_invoice_paid_older_api_shape(
        self, mock_settings, mock_construct, mock_get_client, client, db, lab, admin_user
    ):
        """Events sent with an API version before 2025-03-31 carry a top-level subscription."""
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = MagicMock(status="active")
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_legacy"
        lab.stripe_subscription_id = "sub_legacy"
        lab.billing_status = "past_due"
        db.commit()

        event = self._make_event("invoice.paid", {"customer": "cus_legacy", "subscription": "sub_legacy"})
        assert self._post(client, mock_construct, event).status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "active"

    @pytest.mark.parametrize("event_type", [
        "invoice.marked_uncollectible", "invoice.payment_failed", "invoice.paid",
    ])
    @pytest.mark.parametrize("invoice", [
        {"customer": "cus_keep", "parent": {"subscription_details": {"subscription": "sub_old"}}},
        {"customer": "cus_keep", "parent": None},
    ], ids=["replaced-subscription", "one-off"])
    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_invoice_for_other_subscription_is_ignored(
        self, mock_settings, mock_construct, mock_get_client, invoice, event_type, client, db, lab, admin_user
    ):
        """Only invoices for the lab's current subscription may change its billing state."""
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = MagicMock(status="canceled")
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_keep"
        lab.stripe_subscription_id = "sub_new"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        assert self._post(client, mock_construct, self._make_event(event_type, invoice)).status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.is_active is True
        assert lab.stripe_subscription_id == "sub_new"

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_one_off_invoice_ignored_for_lab_without_subscription(
        self, mock_settings, mock_construct, client, db, lab, admin_user
    ):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        lab.stripe_customer_id = "cus_nosub"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = self._make_event("invoice.marked_uncollectible", {"customer": "cus_nosub", "parent": None})
        assert self._post(client, mock_construct, event).status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "active"


class TestBillingEndpoints:
    """The billing status, checkout and customer portal endpoints refuse callers or labs
    that can't use them.
    """
    def test_billing_status_requires_auth(self, client):
        res = client.get("/api/labs/billing/status")
        assert res.status_code == 401

    def test_billing_status(self, client, auth_headers, lab):
        res = client.get("/api/labs/billing/status", headers=auth_headers)
        assert res.status_code == 200
        data = res.json()
        assert data["billing_status"] == "trial"
        assert data["has_subscription"] is False
        assert data["plan_name"] == "Free Trial"

    @patch("app.routers.labs.app_settings")
    def test_checkout_requires_stripe_config(self, mock_settings, client, auth_headers):
        mock_settings.STRIPE_SECRET_KEY = None
        res = client.post("/api/labs/billing/checkout", json={
            "success_url": "http://localhost/success",
            "cancel_url": "http://localhost/cancel",
        }, headers=auth_headers)
        assert res.status_code == 501

    def test_portal_requires_stripe_customer(self, client, auth_headers, lab):
        res = client.post("/api/labs/billing/portal", json={
            "return_url": "http://localhost/billing",
        }, headers=auth_headers)
        # Should fail because lab has no stripe_customer_id, or Stripe not configured
        assert res.status_code in (400, 501)


class TestEventCleanup:
    """Clearing old processed webhook events: super admin only, and only events past the retention period."""
    def test_cleanup_requires_super_admin(self, client, auth_headers):
        res = client.delete("/api/stripe/events/cleanup", headers=auth_headers)
        assert res.status_code == 403

    def test_cleanup_deletes_old_events(self, client, db, super_admin, super_token):
        old = StripeEvent(
            stripe_event_id="evt_old",
            event_type="invoice.paid",
            processed_at=datetime.now(timezone.utc) - timedelta(days=31),
        )
        recent = StripeEvent(
            stripe_event_id="evt_recent",
            event_type="invoice.paid",
            processed_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db.add_all([old, recent])
        db.commit()

        res = client.delete(
            "/api/stripe/events/cleanup",
            headers={"Authorization": f"Bearer {super_token}"},
        )
        assert res.status_code == 200
        assert res.json()["deleted"] == 1

        remaining = db.query(StripeEvent).all()
        assert len(remaining) == 1
        assert remaining[0].stripe_event_id == "evt_recent"


class TestTrialExpiration:
    """A lab whose trial has ended is read-only; one still in trial can make changes."""
    def test_expired_trial_blocks_writes(self, client, auth_headers, lab, db):
        lab.billing_status = "trial"
        lab.trial_ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        lab.is_active = True
        db.commit()

        # Clear the suspension cache so it fetches fresh data
        from app.core.cache import suspension_cache as _suspension_cache
        _suspension_cache.clear()

        # POST should be blocked for expired trial
        res = client.post("/api/antibodies/", json={
            "target": "CD3",
            "fluorochrome": "FITC",
        }, headers=auth_headers)
        assert res.status_code == 403
        assert "trial has expired" in res.json()["detail"]

    def test_active_trial_allows_writes(self, client, auth_headers, lab, db):
        lab.billing_status = "trial"
        lab.trial_ends_at = datetime.now(timezone.utc) + timedelta(days=5)
        lab.is_active = True
        db.commit()

        from app.core.cache import suspension_cache as _suspension_cache
        _suspension_cache.clear()

        # POST should be allowed for active trial (may fail for other reasons but not 403 trial expired)
        res = client.post("/api/antibodies/", json={
            "target": "CD3",
            "fluorochrome": "FITC",
        }, headers=auth_headers)
        assert res.status_code != 403 or "trial" not in res.json().get("detail", "")


class TestCreateTrialSubscription:
    """Creating the Stripe trial subscription at sign-up, and leaving the lab without one,
    instead of failing, when Stripe is down.
    """
    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_success(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_settings.STRIPE_PRICE_ID = "price_test"

        mock_sub = MagicMock()
        mock_sub.id = "sub_trial_123"
        mock_sub.trial_end = int((datetime.now(timezone.utc) + timedelta(days=7)).timestamp())

        mock_client = MagicMock()
        mock_client.subscriptions.create.return_value = mock_sub
        mock_client.customers.create.return_value = MagicMock(id="cus_new")
        mock_get_client.return_value = mock_client

        result = create_trial_subscription(db, lab)
        db.commit()
        db.refresh(lab)

        assert result == "sub_trial_123"
        assert lab.stripe_subscription_id == "sub_trial_123"
        assert lab.trial_ends_at is not None

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_graceful_failure(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        mock_settings.STRIPE_PRICE_ID = "price_test"

        mock_client = MagicMock()
        mock_client.customers.create.side_effect = Exception("Stripe down")
        mock_get_client.return_value = mock_client

        result = create_trial_subscription(db, lab)

        assert result is None
        assert lab.stripe_subscription_id is None


class TestApplySubscriptionStatusTrialEnd:
    """The lab's trial end date follows Stripe's."""
    def test_syncs_trial_end(self, db, lab, admin_user):
        expected_dt = datetime.now(timezone.utc) + timedelta(days=5)
        trial_end_ts = int(expected_dt.timestamp())
        apply_subscription_status(
            db, lab, "trialing", subscription_id="sub_t1", trial_end=trial_end_ts,
        )
        db.commit()
        db.refresh(lab)

        assert lab.billing_status == "trial"
        assert lab.trial_ends_at is not None
        # SQLite stores naive datetimes, so compare without timezone
        stored = lab.trial_ends_at.replace(tzinfo=timezone.utc) if lab.trial_ends_at.tzinfo is None else lab.trial_ends_at
        assert abs(stored.timestamp() - trial_end_ts) < 2


class TestSubscriptionDeletedGuard:
    """A deleted-subscription event only suspends the lab when it is for the lab's current
    subscription, not an old one.
    """
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_ignores_non_current_subscription(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_guard"
        lab.stripe_subscription_id = "sub_new_paid"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = {
            "id": f"evt_{uuid.uuid4().hex[:24]}",
            "type": "customer.subscription.deleted",
            "data": {"object": {
                "id": "sub_old_trial",
                "customer": "cus_guard",
                "status": "canceled",
            }},
        }
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.is_active is True
        assert lab.stripe_subscription_id == "sub_new_paid"

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_current_subscription_deleted_suspends(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_expire"
        lab.stripe_subscription_id = "sub_trial_expire"
        lab.billing_status = "trial"
        lab.is_active = True
        db.commit()

        event = {
            "id": f"evt_{uuid.uuid4().hex[:24]}",
            "type": "customer.subscription.deleted",
            "data": {"object": {
                "id": "sub_trial_expire",
                "customer": "cus_expire",
                "status": "canceled",
            }},
        }
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "cancelled"
        assert lab.is_active is False


def _make_event(event_type, data, event_id=None):
    """A minimal Stripe event wrapping `data`, with a random id unless one is given."""
    return {
        "id": event_id or f"evt_{uuid.uuid4().hex[:24]}",
        "type": event_type,
        "data": {"object": data},
    }


class TestTrialConversionCheckout:
    """Paying at checkout during a trial cancels the trial subscription, so the lab isn't billed twice."""
    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_trial_conversion_cancels_old_sub(self, mock_settings, mock_construct,
                                               mock_get_client, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = "sk_test"

        mock_sub = MagicMock()
        mock_sub.status = "active"
        mock_sub.current_period_end = 1700000000
        mock_sub.cancel_at_period_end = False

        mock_client = MagicMock()
        mock_client.subscriptions.retrieve.return_value = mock_sub
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_trial"
        lab.stripe_subscription_id = "sub_trial_old"
        lab.billing_status = "trial"
        lab.is_active = True
        db.commit()

        event = _make_event("checkout.session.completed", {
            "client_reference_id": str(lab.id),
            "customer": "cus_trial",
            "subscription": "sub_new",
            "mode": "subscription",
            "customer_details": {"email": "billing@lab.com"},
            "metadata": {
                "cancel_trial_subscription": "sub_trial_old",
            },
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        mock_client.subscriptions.cancel.assert_called_once_with("sub_trial_old")

        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.stripe_subscription_id == "sub_new"
        assert lab.current_period_end is not None


class TestSubscriptionUpdated:
    """Subscription created and updated events, including a cancellation scheduled for the
    end of the period.
    """
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_cancel_at_period_end(self, mock_settings, mock_construct,
                                   client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_cap"
        lab.stripe_subscription_id = "sub_cap"
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        event = _make_event("customer.subscription.updated", {
            "id": "sub_cap",
            "customer": "cus_cap",
            "status": "active",
            "current_period_end": 1700000000,
            "trial_end": None,
            "cancel_at_period_end": True,
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.cancel_at_period_end is True
        assert lab.billing_status == "active"

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_subscription_created(self, mock_settings, mock_construct,
                                   client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_new"
        lab.billing_status = "trial"
        lab.is_active = True
        db.commit()

        event = _make_event("customer.subscription.created", {
            "id": "sub_new",
            "customer": "cus_new",
            "status": "trialing",
            "current_period_end": 1700000000,
            "trial_end": 1700000000,
            "cancel_at_period_end": False,
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.stripe_subscription_id == "sub_new"
        assert lab.billing_status == "trial"


class TestDisputeHandler:
    """A card dispute is matched to its lab through the charge's customer."""
    @patch("app.routers.stripe_webhook.get_stripe_client")
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_resolves_customer_from_charge_string(self, mock_settings,
                                                    mock_construct, mock_get_client,
                                                    client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        mock_charge = MagicMock()
        mock_charge.customer = "cus_disputed"
        mock_client = MagicMock()
        mock_client.charges.retrieve.return_value = mock_charge
        mock_get_client.return_value = mock_client

        lab.stripe_customer_id = "cus_disputed"
        db.commit()

        event = _make_event("charge.dispute.created", {
            "charge": "ch_123",
            "amount": 42000,
            "reason": "fraudulent",
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200
        mock_client.charges.retrieve.assert_called_once_with("ch_123")


class TestCustomerUpdated:
    """A billing email changed in Stripe is copied onto the lab."""
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_syncs_billing_email(self, mock_settings, mock_construct,
                                  client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_email"
        lab.billing_email = "old@lab.com"
        db.commit()

        event = _make_event("customer.updated", {
            "id": "cus_email",
            "email": "new@lab.com",
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_email == "new@lab.com"


class TestSubscriptionDeletedResetsCancel:
    """Once a subscription is deleted, the lab no longer shows a pending end-of-period cancellation."""
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_resets_cancel_at_period_end(self, mock_settings, mock_construct,
                                          client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"

        lab.stripe_customer_id = "cus_reset"
        lab.stripe_subscription_id = "sub_reset"
        lab.billing_status = "active"
        lab.is_active = True
        lab.cancel_at_period_end = True
        db.commit()

        event = _make_event("customer.subscription.deleted", {
            "id": "sub_reset",
            "customer": "cus_reset",
            "status": "canceled",
        })
        mock_construct.return_value = event

        res = client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )
        assert res.status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "cancelled"
        assert lab.cancel_at_period_end is False


class TestCheckoutGuards:
    """A lab that is already paying, or past due, can't start a second checkout."""
    @patch("app.routers.labs.app_settings")
    def test_active_lab_cannot_checkout(self, mock_settings, client, auth_headers, lab, db):
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        lab.billing_status = "active"
        db.commit()

        res = client.post("/api/labs/billing/checkout", json={
            "success_url": "http://localhost/success",
            "cancel_url": "http://localhost/cancel",
        }, headers=auth_headers)
        assert res.status_code == 409

    @patch("app.routers.labs.app_settings")
    def test_past_due_lab_cannot_checkout(self, mock_settings, client, auth_headers, lab, db):
        mock_settings.STRIPE_SECRET_KEY = "sk_test"
        lab.billing_status = "past_due"
        db.commit()

        res = client.post("/api/labs/billing/checkout", json={
            "success_url": "http://localhost/success",
            "cancel_url": "http://localhost/cancel",
        }, headers=auth_headers)
        assert res.status_code == 409


class TestApplyStatusCancelAtPeriodEnd:
    """The lab's pending-cancellation flag follows Stripe's cancel_at_period_end."""
    def test_sets_cancel_at_period_end(self, db, lab, admin_user):
        lab.billing_status = "active"
        lab.is_active = True
        db.commit()

        apply_subscription_status(
            db, lab, "active", subscription_id="sub_cap",
            cancel_at_period_end=True,
        )
        db.commit()
        db.refresh(lab)

        assert lab.cancel_at_period_end is True
        assert lab.billing_status == "active"

    def test_clears_cancel_at_period_end(self, db, lab, admin_user):
        lab.billing_status = "active"
        lab.is_active = True
        lab.cancel_at_period_end = True
        db.commit()

        apply_subscription_status(
            db, lab, "active", subscription_id="sub_cap",
            cancel_at_period_end=False,
        )
        db.commit()
        db.refresh(lab)

        assert lab.cancel_at_period_end is False


class TestValidateRedirectUrl:
    """Checkout and portal return addresses must be on LabAid's own site, so they can't send
    people elsewhere.
    """
    def test_valid_origin_accepted(self):
        import app.services.stripe_service as svc
        original = svc._ALLOWED_ORIGINS
        try:
            svc._ALLOWED_ORIGINS = {"https://localhost:5173"}
            result = svc.validate_redirect_url("https://localhost:5173/billing?success=true")
            assert result == "https://localhost:5173/billing?success=true"
        finally:
            svc._ALLOWED_ORIGINS = original

    def test_invalid_origin_rejected(self):
        import app.services.stripe_service as svc
        original = svc._ALLOWED_ORIGINS
        try:
            svc._ALLOWED_ORIGINS = {"https://localhost:5173"}
            with pytest.raises(ValueError, match="Invalid redirect URL origin"):
                svc.validate_redirect_url("https://evil.com/steal")
        finally:
            svc._ALLOWED_ORIGINS = original


class TestReconcileSubscriptions:
    """The hourly cron calls /api/internal/reconcile-subscriptions."""

    def _run(self, client, client_mock):
        """Call the hourly reconcile job as the cron would, with Stripe mocked."""
        from app.core.config import settings
        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"), \
                patch.object(settings, "STRIPE_SECRET_KEY", "sk_test"), \
                patch("app.services.stripe_service.get_stripe_client", return_value=client_mock):
            return client.post("/api/internal/reconcile-subscriptions",
                               headers={"Authorization": "Bearer cron-secret"})

    def _stripe(self, status="active", invoice_status="open"):
        """A Stripe client mock reporting the given subscription and latest invoice status."""
        stripe_client = MagicMock()
        stripe_client.subscriptions.retrieve.return_value = MagicMock(
            id="sub_r", status=status, latest_invoice="in_r", trial_end=None, cancel_at_period_end=False,
        )
        stripe_client.invoices.retrieve.return_value = MagicMock(status=invoice_status)
        return stripe_client

    def _lab(self, db, lab, billing_status):
        """Point the lab at the mocked subscription with a (possibly stale) billing status."""
        lab.stripe_subscription_id = "sub_r"
        lab.billing_status = billing_status
        db.commit()

    def test_fixes_drifted_status(self, client, db, lab, admin_user):
        self._lab(db, lab, "past_due")
        res = self._run(client, self._stripe("active", "paid"))
        assert res.status_code == 200
        assert res.json()["fixed"] == 1
        db.refresh(lab)
        assert lab.billing_status == "active"

    def test_no_change_when_in_sync(self, client, db, lab, admin_user):
        self._lab(db, lab, "active")
        res = self._run(client, self._stripe("active", "paid"))
        assert res.json()["fixed"] == 0

    def test_keeps_invoice_pending_until_paid(self, client, db, lab, admin_user):
        self._lab(db, lab, "invoice_pending")
        res = self._run(client, self._stripe("active", "open"))
        assert res.json()["fixed"] == 0
        db.refresh(lab)
        assert lab.billing_status == "invoice_pending"

    def test_fails_when_stripe_fails_for_every_lab(self, client, db, lab, admin_user):
        """A bad key or outage must fail the cron run, not report success."""
        self._lab(db, lab, "active")
        stripe_client = MagicMock()
        stripe_client.subscriptions.retrieve.side_effect = Exception("Invalid API key")
        res = self._run(client, stripe_client)
        assert res.status_code == 502


class TestInvoiceSent:
    """``invoice.sent`` fires for new invoices and again for every overdue reminder."""

    @staticmethod
    def _post(client, mock_construct, subscription_id):
        """Send an invoice.sent event for the given subscription to the webhook."""
        event = _make_event("invoice.sent", {
            "customer": "cus_sent",
            "status": "open",
            "parent": {"subscription_details": {"subscription": subscription_id}},
        })
        mock_construct.return_value = event
        return client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )

    @staticmethod
    def _lab(db, lab, billing_status, is_active=True):
        """Give the lab a Stripe customer, a current subscription and a billing status."""
        lab.stripe_customer_id = "cus_sent"
        lab.stripe_subscription_id = "sub_current"
        lab.billing_status = billing_status
        lab.is_active = is_active
        db.commit()

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_renewal_invoice_marks_active_lab_pending(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        self._lab(db, lab, "active")

        assert self._post(client, mock_construct, "sub_current").status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "invoice_pending"
        assert lab.is_active is True
        audit = db.query(AuditLog).filter(AuditLog.lab_id == lab.id, AuditLog.action == "lab.billing_updated").one()
        assert "invoice_pending" in audit.note

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_reminder_keeps_overdue_lab_past_due(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        self._lab(db, lab, "past_due")

        assert self._post(client, mock_construct, "sub_current").status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "past_due"

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_reminder_does_not_reopen_cancelled_lab(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        self._lab(db, lab, "cancelled", is_active=False)

        assert self._post(client, mock_construct, "sub_current").status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "cancelled"
        assert lab.is_active is False

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    @patch("app.routers.stripe_webhook.settings")
    def test_invoice_for_other_subscription_ignored(self, mock_settings, mock_construct, client, db, lab, admin_user):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        self._lab(db, lab, "active")

        assert self._post(client, mock_construct, "sub_replaced").status_code == 200

        db.refresh(lab)
        assert lab.billing_status == "active"


class TestUpgradePlan:
    """The Enterprise upgrade must bill the prorated difference now, not at the next renewal."""

    @staticmethod
    def _client(collection_method):
        """A Stripe client mock whose subscription is on the Standard price and paid by the
        given method (card or invoice).
        """
        sub = MagicMock(collection_method=collection_method)
        sub.__getitem__.side_effect = lambda key: {
            "items": {"data": [{"id": "si_1", "price": {"id": "price_std"}}]},
        }[key]
        client = MagicMock()
        client.subscriptions.retrieve.return_value = sub
        return client

    @staticmethod
    def _lab(db, lab):
        """Make the lab an active Standard subscriber."""
        lab.stripe_customer_id = "cus_up"
        lab.stripe_subscription_id = "sub_up"
        lab.billing_status = "active"
        lab.plan_tier = "standard"
        db.commit()

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_card_upgrade_charges_now_or_fails(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_ENTERPRISE_PRICE_ID = "price_ent"
        client = self._client("charge_automatically")
        mock_get_client.return_value = client
        self._lab(db, lab)

        upgrade_plan(db, lab, admin_user.id)

        params = client.subscriptions.update.call_args.kwargs["params"]
        assert params["proration_behavior"] == "always_invoice"
        assert params["payment_behavior"] == "error_if_incomplete"
        client.invoices.finalize_invoice.assert_not_called()

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_invoice_upgrade_sends_invoice_now(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_ENTERPRISE_PRICE_ID = "price_ent"
        mock_settings.STRIPE_CHECK_ADDRESS = None
        client = self._client("send_invoice")
        client.subscriptions.retrieve.side_effect = [
            client.subscriptions.retrieve.return_value,
            MagicMock(latest_invoice=MagicMock(id="in_prorated", status="draft")),
        ]
        mock_get_client.return_value = client
        self._lab(db, lab)

        upgrade_plan(db, lab, admin_user.id)

        params = client.subscriptions.update.call_args.kwargs["params"]
        assert params["proration_behavior"] == "always_invoice"
        assert "payment_behavior" not in params
        client.invoices.finalize_invoice.assert_called_once_with("in_prorated")
        client.invoices.send_invoice.assert_called_once_with("in_prorated")

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_preview_matches_immediate_invoice(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_ENTERPRISE_PRICE_ID = "price_ent"
        client = self._client("charge_automatically")
        client.invoices.create_preview.return_value = MagicMock(lines=MagicMock(data=[]), currency="usd")
        mock_get_client.return_value = client
        self._lab(db, lab)

        preview_upgrade(lab)

        details = client.invoices.create_preview.call_args.kwargs["params"]["subscription_details"]
        assert details["proration_behavior"] == "always_invoice"


def _sub_on_price(price_id):
    """A Stripe subscription mock whose single item is on ``price_id``."""
    sub = MagicMock(collection_method="charge_automatically")
    sub.__getitem__.side_effect = lambda key: {
        "items": {"data": [{"id": "si_1", "price": {"id": price_id}}]},
    }[key]
    return sub


def _user_headers(db, lab, role, email):
    """Add a user with the given role to the lab and return their auth headers."""
    user = User(
        id=uuid.uuid4(), lab_id=lab.id, email=email, hashed_password=hash_password("pw"),
        full_name=email, role=role, is_active=True, must_change_password=False,
    )
    db.add(user)
    db.commit()
    token = create_access_token({"sub": str(user.id), "lab_id": str(lab.id), "role": role.value})
    return {"Authorization": f"Bearer {token}"}


class TestMonthlyBilling:
    """Standard is sold yearly or monthly (card only); Enterprise only yearly."""

    @staticmethod
    def _prices(mock_settings):
        """Set distinct yearly, monthly and Enterprise price ids so tests can tell which one was used."""
        mock_settings.STRIPE_PRICE_ID = "price_year"
        mock_settings.STRIPE_MONTHLY_PRICE_ID = "price_month"
        mock_settings.STRIPE_ENTERPRISE_PRICE_ID = "price_ent"

    @patch("app.services.stripe_service.settings")
    def test_price_for_each_plan_and_interval(self, mock_settings):
        self._prices(mock_settings)
        assert _resolve_price_id(None) == "price_year"
        assert _resolve_price_id("standard", "month") == "price_month"
        assert _resolve_price_id("enterprise") == "price_ent"
        with pytest.raises(ValueError):
            _resolve_price_id("enterprise", "month")
        mock_settings.STRIPE_MONTHLY_PRICE_ID = None
        with pytest.raises(ValueError):
            _resolve_price_id("standard", "month")

    @patch("app.services.stripe_service.settings")
    def test_monthly_price_is_standard_tier_and_monthly_interval(self, mock_settings):
        self._prices(mock_settings)
        assert _resolve_plan_tier("price_month") == "standard"
        assert _resolve_billing_interval("price_month") == "month"
        assert _resolve_billing_interval("price_year") == "year"
        assert _resolve_billing_interval("price_ent") == "year"

    @patch("app.services.stripe_service.create_checkout_session", return_value="https://checkout")
    @patch("app.services.stripe_service.settings")
    @patch("app.routers.labs.app_settings")
    def test_checkout_uses_monthly_price(self, mock_app_settings, mock_settings, mock_checkout, client, auth_headers):
        mock_app_settings.STRIPE_SECRET_KEY = "sk_test"
        self._prices(mock_settings)
        res = client.post("/api/labs/billing/checkout", json={
            "success_url": "http://localhost/s", "cancel_url": "http://localhost/c",
            "plan_tier": "standard", "billing_interval": "month",
        }, headers=auth_headers)
        assert res.status_code == 200
        assert mock_checkout.call_args.kwargs["price_id"] == "price_month"

    @patch("app.services.stripe_service.create_checkout_session", return_value="https://checkout")
    @patch("app.services.stripe_service.settings")
    @patch("app.routers.labs.app_settings")
    def test_checkout_refuses_monthly_enterprise_and_unknown_interval(
        self, mock_app_settings, mock_settings, mock_checkout, client, auth_headers,
    ):
        mock_app_settings.STRIPE_SECRET_KEY = "sk_test"
        self._prices(mock_settings)
        base = {"success_url": "http://localhost/s", "cancel_url": "http://localhost/c"}
        res = client.post("/api/labs/billing/checkout", json={
            **base, "plan_tier": "enterprise", "billing_interval": "month",
        }, headers=auth_headers)
        assert res.status_code == 400
        res = client.post("/api/labs/billing/checkout", json={
            **base, "billing_interval": "week",
        }, headers=auth_headers)
        assert res.status_code == 422
        mock_checkout.assert_not_called()

    @patch("app.services.stripe_service.get_subscription_details")
    @patch("app.routers.labs.app_settings")
    def test_status_reports_billing_interval(self, mock_app_settings, mock_details, client, auth_headers, db, lab):
        mock_app_settings.STRIPE_SECRET_KEY = "sk_test"
        lab.stripe_subscription_id = "sub_m"
        lab.billing_status = "active"
        db.commit()
        mock_details.return_value = {
            "status": "active", "current_period_start": 1, "current_period_end": 2, "created": 1,
            "collection_method": "charge_automatically", "cancel_at_period_end": False,
            "latest_invoice_status": "paid", "trial_end": None, "cancellation_reason": None,
            "plan_tier": "standard", "billing_interval": "month",
        }
        res = client.get("/api/labs/billing/status", headers=auth_headers)
        assert res.json()["billing_interval"] == "month"

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_monthly_lab_cannot_switch_to_invoice(self, mock_settings, mock_get_client, lab):
        self._prices(mock_settings)
        client = MagicMock()
        client.subscriptions.retrieve.return_value = _sub_on_price("price_month")
        mock_get_client.return_value = client
        lab.stripe_subscription_id = "sub_m"
        with pytest.raises(ValueError):
            switch_to_invoice(lab)
        client.subscriptions.update.assert_not_called()

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_trial_to_invoice_moves_item_to_chosen_price(self, mock_settings, mock_get_client, db, lab):
        self._prices(mock_settings)
        mock_settings.STRIPE_CHECK_ADDRESS = None
        client = MagicMock()
        client.subscriptions.retrieve.return_value = _sub_on_price("price_old")
        client.subscriptions.update.return_value = MagicMock(latest_invoice=None)
        mock_get_client.return_value = client
        lab.stripe_subscription_id = "sub_trial"

        convert_trial_to_invoice(db, lab, price_id="price_ent")

        params = client.subscriptions.update.call_args.kwargs["params"]
        assert params["items"] == [{"id": "si_1", "price": "price_ent"}]

        convert_trial_to_invoice(db, lab)
        params = client.subscriptions.update.call_args.kwargs["params"]
        assert params["items"] == [{"id": "si_1", "price": "price_year"}]


class TestSwitchToAnnual:
    """A monthly lab moves to the annual price now and its card is charged the difference."""

    @staticmethod
    def _setup(mock_settings, mock_get_client, db, lab, price="price_month"):
        """Mock a lab subscribed on the given price and return the Stripe client mock."""
        mock_settings.STRIPE_PRICE_ID = "price_year"
        mock_settings.STRIPE_MONTHLY_PRICE_ID = "price_month"
        client = MagicMock()
        client.subscriptions.retrieve.return_value = _sub_on_price(price)
        mock_get_client.return_value = client
        lab.stripe_subscription_id = "sub_m"
        lab.billing_status = "active"
        lab.cancel_at_period_end = False
        db.commit()
        return client

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_charges_now_or_fails(self, mock_settings, mock_get_client, db, lab):
        client = self._setup(mock_settings, mock_get_client, db, lab)
        switch_to_annual(lab)
        params = client.subscriptions.update.call_args.kwargs["params"]
        assert params["items"] == [{"id": "si_1", "price": "price_year"}]
        assert params["proration_behavior"] == "always_invoice"
        assert params["payment_behavior"] == "error_if_incomplete"

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_refuses_annual_inactive_and_cancelling_labs(self, mock_settings, mock_get_client, db, lab):
        client = self._setup(mock_settings, mock_get_client, db, lab, price="price_year")
        with pytest.raises(ValueError):
            switch_to_annual(lab)

        client = self._setup(mock_settings, mock_get_client, db, lab)
        lab.billing_status = "past_due"
        with pytest.raises(ValueError):
            switch_to_annual(lab)

        lab.billing_status = "active"
        lab.cancel_at_period_end = True
        with pytest.raises(ValueError):
            switch_to_annual(lab)
        client.subscriptions.update.assert_not_called()

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    @patch("app.routers.labs.app_settings")
    def test_endpoint_switches_own_lab_and_audits(
        self, mock_app_settings, mock_settings, mock_get_client, client, auth_headers, db, lab,
    ):
        mock_app_settings.STRIPE_SECRET_KEY = "sk_test"
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={},
                    stripe_subscription_id="sub_other", billing_status="active")
        db.add(other)
        stripe_client = self._setup(mock_settings, mock_get_client, db, lab)

        res = client.post("/api/labs/billing/switch-to-annual", headers=auth_headers)

        assert res.status_code == 200
        assert stripe_client.subscriptions.update.call_args.args[0] == "sub_m"
        entry = db.query(AuditLog).filter(AuditLog.lab_id == lab.id, AuditLog.action == "lab.billing_updated").one()
        assert "annual" in entry.note
        assert db.query(AuditLog).filter(AuditLog.lab_id == other.id).count() == 0

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    @patch("app.routers.labs.app_settings")
    def test_endpoint_requires_lab_admin(
        self, mock_app_settings, mock_settings, mock_get_client, client, db, lab,
    ):
        mock_app_settings.STRIPE_SECRET_KEY = "sk_test"
        stripe_client = self._setup(mock_settings, mock_get_client, db, lab)
        headers = _user_headers(db, lab, UserRole.TECH, "tech@test.com")

        res = client.post("/api/labs/billing/switch-to-annual", headers=headers)

        assert res.status_code == 403
        stripe_client.subscriptions.update.assert_not_called()


class TestInvoicePaymentOptions:
    """Invoice labs can pay by card or ACH, and checks are only offered once there is somewhere to mail them."""

    @patch("app.services.stripe_service.settings")
    def test_footer_omits_check_line_without_address(self, mock_settings):
        mock_settings.STRIPE_CHECK_ADDRESS = None
        assert "check" not in invoice_footer().lower()

    @patch("app.services.stripe_service.settings")
    def test_footer_gives_check_address_when_set(self, mock_settings):
        mock_settings.STRIPE_CHECK_ADDRESS = "1 Main St, Boston, MA"
        assert "Mail to: 1 Main St, Boston, MA" in invoice_footer()

    @patch("app.services.stripe_service.get_stripe_client")
    @patch("app.services.stripe_service.settings")
    def test_invoice_subscription_accepts_card_and_ach(self, mock_settings, mock_get_client, db, lab, admin_user):
        mock_settings.STRIPE_CHECK_ADDRESS = None
        mock_settings.STRIPE_PRICE_ID = "price_std"
        client = MagicMock()
        client.subscriptions.create.return_value = MagicMock(id="sub_inv", latest_invoice=None)
        mock_get_client.return_value = client
        lab.stripe_customer_id = "cus_inv"
        db.commit()

        create_invoice_subscription(db, lab)

        params = client.subscriptions.create.call_args.kwargs["params"]
        assert params["payment_settings"]["payment_method_types"] == ["card", "us_bank_account"]


class TestInvoiceCreated:
    """Renewal invoices get the current footer while Stripe still holds them as drafts."""

    @staticmethod
    def _post(client, mock_construct, **invoice):
        """Send an invoice.created event for a draft renewal invoice to the webhook, with
        any field overridden.
        """
        event = _make_event("invoice.created", {
            "id": "in_renewal",
            "customer": "cus_created",
            "status": "draft",
            "collection_method": "send_invoice",
            "parent": {"subscription_details": {"subscription": "sub_current"}},
            **invoice,
        })
        mock_construct.return_value = event
        return client.post(
            "/api/stripe/webhook",
            content=json.dumps(event).encode(),
            headers={"stripe-signature": "valid_sig"},
        )

    @pytest.fixture
    def stripe_client(self, db, lab):
        """The lab's Stripe client, mocked, with a mailing address set so invoices get the
        pay-by-check footer.
        """
        lab.stripe_customer_id = "cus_created"
        lab.stripe_subscription_id = "sub_current"
        db.commit()
        client = MagicMock()
        with patch("app.routers.stripe_webhook.get_stripe_client", return_value=client), \
                patch("app.routers.stripe_webhook.settings") as mock_settings, \
                patch("app.services.stripe_service.settings") as service_settings:
            mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
            mock_settings.STRIPE_SECRET_KEY = "sk_test"
            service_settings.STRIPE_CHECK_ADDRESS = "1 Main St"
            yield client

    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    def test_sets_footer_on_draft_renewal(self, mock_construct, stripe_client, client, db, lab, admin_user):
        assert self._post(client, mock_construct).status_code == 200
        stripe_client.invoices.update.assert_called_once()
        args, kwargs = stripe_client.invoices.update.call_args
        assert args[0] == "in_renewal"
        assert "Mail to: 1 Main St" in kwargs["params"]["footer"]

    @pytest.mark.parametrize("invoice", [
        {"collection_method": "charge_automatically"},
        {"status": "open"},
        {"parent": {"subscription_details": {"subscription": "sub_replaced"}}},
    ], ids=["card", "finalized", "other-subscription"])
    @patch("app.routers.stripe_webhook.stripe.Webhook.construct_event")
    def test_leaves_other_invoices_alone(self, mock_construct, invoice, stripe_client, client, db, lab, admin_user):
        assert self._post(client, mock_construct, **invoice).status_code == 200
        stripe_client.invoices.update.assert_not_called()
