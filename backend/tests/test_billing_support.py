"""Tests for billing support cases: free days on a paid plan, and admin suspensions.

Stripe can only push a renewal later by giving free days, which it reports
as a trial, so a paying lab must not drop back to Trial. A super admin's
suspension must hold whatever Stripe says, and lifting it must never reopen
a lab that hasn't paid.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.core.cache import suspension_cache
from app.models.models import AuditLog
from app.services.billing_metrics_service import compute_metrics, is_signup_trial
from app.services.stripe_service import apply_subscription_status, effective_status, is_paid_free_period
from tests.test_billing_metrics import LABS, NOW, sub as metrics_sub, ts


def _sub(status, end_behavior):
    return {"id": "sub_x", "customer": "cus_x", "status": status,
            "trial_settings": {"end_behavior": {"missing_payment_method": end_behavior}}}


class TestEffectiveStatus:
    def test_signup_trial_stays_a_trial(self):
        assert effective_status(_sub("trialing", "cancel")) == "trialing"

    def test_free_days_on_paid_plan_count_as_active(self):
        assert is_paid_free_period(_sub("trialing", "create_invoice"))
        assert effective_status(_sub("trialing", "create_invoice")) == "active"

    def test_reads_sdk_objects(self):
        obj = MagicMock(status="trialing")
        obj.trial_settings.end_behavior.missing_payment_method = "create_invoice"
        assert effective_status(obj) == "active"

    def test_other_statuses_unchanged(self):
        for status in ("active", "past_due", "canceled"):
            assert effective_status(_sub(status, "create_invoice")) == status


def _post_event(client, event_type, data):
    event = {"id": f"evt_{event_type}_{data['id']}", "type": event_type, "data": {"object": data}}
    with patch("app.routers.stripe_webhook.settings") as mock_settings, \
            patch("app.routers.stripe_webhook.stripe.Webhook.construct_event", return_value=event):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = ""
        return client.post("/api/stripe/webhook", content=json.dumps(event).encode(),
                           headers={"stripe-signature": "sig"})


class TestFreeDaysWebhook:
    def test_paid_lab_given_free_days_stays_active(self, client, db, lab, admin_user):
        lab.stripe_customer_id = "cus_x"
        lab.stripe_subscription_id = "sub_x"
        lab.billing_status = "active"
        db.commit()
        renewal = int((datetime.now(timezone.utc) + timedelta(days=400)).timestamp())
        data = {**_sub("trialing", "create_invoice"), "trial_end": renewal, "cancel_at_period_end": False,
                "items": {"data": [{"id": "si_x", "current_period_end": renewal}]}}
        assert _post_event(client, "customer.subscription.updated", data).status_code == 200
        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.trial_ends_at is None

    def test_signup_trial_update_keeps_trial(self, client, db, lab, admin_user):
        lab.stripe_customer_id = "cus_x"
        lab.stripe_subscription_id = "sub_x"
        lab.billing_status = "trial"
        db.commit()
        data = {**_sub("trialing", "cancel"), "trial_end": int(NOW.timestamp()) + 86400 * 400,
                "cancel_at_period_end": False}
        assert _post_event(client, "customer.subscription.updated", data).status_code == 200
        db.refresh(lab)
        assert lab.billing_status == "trial"


class TestFreeDaysReconcile:
    def test_reconcile_does_not_flip_paid_lab_to_trial(self, client, db, lab, admin_user):
        from app.core.config import settings
        lab.stripe_subscription_id = "sub_x"
        lab.billing_status = "active"
        db.commit()
        stripe_client = MagicMock()
        sub = MagicMock(id="sub_x", status="trialing", latest_invoice=None, trial_end=None, cancel_at_period_end=False)
        sub.trial_settings.end_behavior.missing_payment_method = "create_invoice"
        stripe_client.subscriptions.retrieve.return_value = sub
        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"), \
                patch.object(settings, "STRIPE_SECRET_KEY", "sk_test"), \
                patch("app.services.stripe_service.get_stripe_client", return_value=stripe_client):
            res = client.post("/api/internal/reconcile-subscriptions",
                              headers={"Authorization": "Bearer cron-secret"})
        assert res.json()["fixed"] == 0
        db.refresh(lab)
        assert lab.billing_status == "active"


class TestFreeDaysMetrics:
    def _free_days_sub(self):
        s = metrics_sub("s1", "cus_A", "trialing", start=NOW - timedelta(days=300),
                        trial_start=NOW - timedelta(days=5), trial_end=NOW + timedelta(days=100),
                        period_end=NOW + timedelta(days=100))
        s["start_date"] = s["created"] = ts(NOW - timedelta(days=300))
        return s

    def test_free_days_are_not_a_signup_trial(self):
        assert not is_signup_trial(self._free_days_sub())
        signup = metrics_sub("s2", "cus_B", "trialing", trial_start=NOW - timedelta(days=2),
                             trial_end=NOW + timedelta(days=5))
        assert is_signup_trial(signup)

    def test_paid_lab_with_free_days_keeps_its_revenue(self):
        result = compute_metrics([self._free_days_sub()], LABS, NOW)
        assert result["mrr_cents"] == 20000
        assert result["trials"]["active"] == 0


def _super(super_token):
    return {"Authorization": f"Bearer {super_token}"}


def _write(client, auth_headers):
    suspension_cache.clear()
    return client.post("/api/antibodies/", json={"target": "CD3", "fluorochrome": "FITC"}, headers=auth_headers)


def _paid_stripe_lab(db, lab):
    lab.stripe_customer_id = "cus_x"
    lab.stripe_subscription_id = "sub_x"
    lab.billing_status = "active"
    lab.is_active = True
    db.commit()


class TestAdminSuspension:
    def test_suspend_blocks_paid_lab_even_when_stripe_says_active(
        self, client, db, lab, admin_user, auth_headers, super_token,
    ):
        _paid_stripe_lab(db, lab)
        res = client.patch(f"/api/labs/{lab.id}/suspend", json={"suspended": True}, headers=_super(super_token))
        assert res.status_code == 200
        assert res.json()["suspended_by_admin"] is True
        with patch("app.main._stripe_says_active", return_value=True):
            res = _write(client, auth_headers)
        assert res.status_code == 403
        assert "suspended" in res.json()["detail"]

    def test_stripe_update_does_not_lift_suspension(self, db, lab, admin_user):
        _paid_stripe_lab(db, lab)
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        apply_subscription_status(db, lab, "active", subscription_id="sub_x")
        assert lab.is_active is False
        assert lab.billing_status == "active"

    def test_lifting_restores_paid_access(self, client, db, lab, admin_user, super_token):
        _paid_stripe_lab(db, lab)
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        res = client.patch(f"/api/labs/{lab.id}/suspend", json={"suspended": False}, headers=_super(super_token))
        assert res.status_code == 200
        db.refresh(lab)
        assert lab.suspended_by_admin is False
        assert lab.is_active is True

    def test_lifting_does_not_reopen_cancelled_lab(self, client, db, lab, admin_user, super_token):
        _paid_stripe_lab(db, lab)
        lab.billing_status = "cancelled"
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        client.patch(f"/api/labs/{lab.id}/suspend", json={"suspended": False}, headers=_super(super_token))
        db.refresh(lab)
        assert lab.suspended_by_admin is False
        assert lab.is_active is False

    def test_manual_billing_change_does_not_lift_suspension(self, client, db, lab, admin_user, super_token):
        lab.billing_status = "past_due"
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        res = client.patch(f"/api/labs/{lab.id}/billing", json={"billing_status": "active"}, headers=_super(super_token))
        assert res.status_code == 200
        db.refresh(lab)
        assert lab.is_active is False

    def test_suspension_is_audited(self, client, db, lab, admin_user, super_admin, super_token):
        _paid_stripe_lab(db, lab)
        client.patch(f"/api/labs/{lab.id}/suspend", json={"suspended": True}, headers=_super(super_token))
        entry = db.query(AuditLog).filter(AuditLog.lab_id == lab.id, AuditLog.action == "lab.suspended").one()
        assert entry.user_id == super_admin.id
        assert json.loads(entry.after_state)["suspended_by_admin"] is True

    def test_lab_admin_cannot_suspend_or_lift(self, client, db, lab, admin_user, auth_headers):
        res = client.patch(f"/api/labs/{lab.id}/suspend", json={"suspended": False}, headers=auth_headers)
        assert res.status_code == 403

    def test_restarting_billing_keeps_lab_suspended(self, client, db, lab, admin_user, super_token):
        """A new subscription for a cancelled lab must not lift an admin suspension."""
        _paid_stripe_lab(db, lab)
        lab.billing_status = "cancelled"
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        stripe_client = MagicMock()
        stripe_client.subscriptions.retrieve.return_value = {"items": {"data": []}}
        with patch("app.routers.labs.app_settings.STRIPE_SECRET_KEY", "sk_test"), \
                patch("app.services.stripe_service.create_invoice_subscription", return_value="sub_new"), \
                patch("app.services.stripe_service.get_stripe_client", return_value=stripe_client):
            res = client.post(f"/api/labs/{lab.id}/admin-subscribe", json={"plan_tier": "standard"},
                              headers=_super(super_token))
        assert res.status_code == 200
        db.refresh(lab)
        assert lab.billing_status == "invoice_pending"
        assert lab.is_active is False

    def test_lab_choosing_invoice_billing_stays_suspended(self, client, db, lab, admin_user, auth_headers):
        """Invoice signup is open to locked labs, so it must respect an admin suspension."""
        lab.billing_status = "cancelled"
        lab.billing_email = "billing@example.com"
        lab.suspended_by_admin = True
        lab.is_active = False
        db.commit()
        stripe_client = MagicMock()
        stripe_client.subscriptions.retrieve.return_value = MagicMock(cancel_at_period_end=False)
        with patch("app.routers.labs.app_settings.STRIPE_SECRET_KEY", "sk_test"), \
                patch("app.services.stripe_service.create_invoice_subscription", return_value="sub_new"), \
                patch("app.services.stripe_service.get_stripe_client", return_value=stripe_client), \
                patch("app.services.stripe_service._get_item_period", return_value=(None, None)):
            suspension_cache.clear()
            res = client.post("/api/labs/billing/invoice", json={}, headers=auth_headers)
        assert res.status_code == 200, res.text
        db.refresh(lab)
        assert lab.billing_status == "invoice_pending"
        assert lab.is_active is False
