"""Tests for billing support cases: free days on a paid plan, and admin suspensions.

Stripe can only push a renewal later by giving free days, which it reports
as a trial, so a paying lab must not drop back to Trial. A super admin's
suspension must hold whatever Stripe says, and lifting it must never reopen
a lab that hasn't paid.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from app.core.cache import suspension_cache
from app.models.models import AuditLog, Lab
from app.services.billing_metrics_service import compute_metrics, is_signup_trial
from app.services.stripe_service import apply_subscription_status, effective_status, is_paid_free_period
from tests.test_billing_metrics import LABS, NOW, sub as metrics_sub, ts


def _sub(status, end_behavior):
    """A webhook-shaped subscription dict with the given status and trial end behavior."""
    return {"id": "sub_x", "customer": "cus_x", "status": status,
            "trial_settings": {"end_behavior": {"missing_payment_method": end_behavior}}}


class TestEffectiveStatus:
    """Free days on a paid plan read as active; signup trials stay trials."""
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
    """Deliver one signed-looking Stripe event to the webhook with Stripe API reads turned off."""
    event = {"id": f"evt_{event_type}_{data['id']}", "type": event_type, "data": {"object": data}}
    with patch("app.routers.stripe_webhook.settings") as mock_settings, \
            patch("app.routers.stripe_webhook.stripe.Webhook.construct_event", return_value=event):
        mock_settings.STRIPE_WEBHOOK_SECRET = "whsec_test"
        mock_settings.STRIPE_SECRET_KEY = ""
        return client.post("/api/stripe/webhook", content=json.dumps(event).encode(),
                           headers={"stripe-signature": "sig"})


class TestFreeDaysWebhook:
    """Subscription webhooks keep a paid lab active during free days."""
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
    """The hourly reconcile doesn't turn a paid lab with free days back into a trial."""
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
    """Revenue metrics keep counting a paid lab through free days and don't call it a trial."""
    def _free_days_sub(self):
        """A subscription paid for 300 days that was then given free days to push its renewal."""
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
    """Auth headers for the super admin."""
    return {"Authorization": f"Bearer {super_token}"}


def _write(client, auth_headers):
    """Try a write as the lab's admin, with the suspension cache cleared so the lab is read fresh."""
    suspension_cache.clear()
    return client.post("/api/antibodies/", json={"target": "CD3", "fluorochrome": "FITC"}, headers=auth_headers)


def _paid_stripe_lab(db, lab):
    """Make the test lab a paying Stripe customer."""
    lab.stripe_customer_id = "cus_x"
    lab.stripe_subscription_id = "sub_x"
    lab.billing_status = "active"
    lab.is_active = True
    db.commit()


class TestAdminSuspension:
    """A super admin's suspension holds whatever Stripe says, and lifting it never reopens an unpaid lab."""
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

    def test_suspended_payer_blocks_its_sister_site_even_when_stripe_says_active(
        self, client, db, lab, admin_user, auth_headers,
    ):
        """A sister site runs on the payer's subscription, so the payer's suspension must hold for it too."""
        payer = Lab(name="Paying Lab", stripe_subscription_id="sub_payer", billing_status="active",
                    is_active=False, suspended_by_admin=True)
        db.add(payer)
        db.flush()
        lab.billed_with_lab_id = payer.id
        db.commit()
        suspension_cache.clear()
        with patch("app.main._stripe_says_active", return_value=True):
            res = _write(client, auth_headers)
        assert res.status_code == 403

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
                patch("app.services.billing_support_service.create_invoice_subscription", return_value="sub_new"), \
                patch("app.services.billing_support_service.get_stripe_client", return_value=stripe_client):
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


# ── Billing panel actions ─────────────────────────────────────────────────

class _Obj(dict):
    """A Stripe-like object: attribute and item access over the same data."""
    __getattr__ = dict.get


def _panel_lab(db, lab, status="active"):
    """Link the test lab to a Stripe customer and subscription in the given billing status."""
    lab.stripe_customer_id = "cus_lab"
    lab.stripe_subscription_id = "sub_lab"
    lab.billing_status = status
    lab.is_active = status != "cancelled"
    db.commit()


def _stripe_sub(status="active", cancel_at_period_end=False, period_end=None):
    """A Stripe-like yearly invoice subscription renewing about 100 days from now unless told otherwise."""
    period_end = period_end or int((datetime.now(timezone.utc) + timedelta(days=100)).timestamp())
    return _Obj(
        id="sub_lab", status=status, cancel_at_period_end=cancel_at_period_end, collection_method="send_invoice",
        trial_end=None, latest_invoice="in_first",
        trial_settings=_Obj(end_behavior=_Obj(missing_payment_method="create_invoice")),
        items=_Obj(data=[_Obj(id="si_1", price=_Obj(id="price_year"), current_period_start=1, current_period_end=period_end)]),
    )


def _panel_stripe(sub=None):
    """A fake Stripe client holding the given subscription, $50 of credit and no invoices or payments."""
    client = MagicMock()
    client.subscriptions.retrieve.return_value = sub or _stripe_sub()
    client.customers.retrieve.return_value = _Obj(balance=-5000)
    client.invoices.list.return_value = _Obj(data=[])
    client.charges.list.return_value = _Obj(data=[])
    return client


def _call(client, stripe_client, method, path, super_token, body=None, details=None):
    """Call a billing panel endpoint as the super admin against the fake Stripe client."""
    from app.core.config import settings
    details = details or {"status": "active", "latest_invoice_status": "paid", "current_period_end": None}
    with patch.object(settings, "STRIPE_SECRET_KEY", "sk_test_x"), \
            patch("app.services.billing_support_service.get_stripe_client", return_value=stripe_client), \
            patch("app.services.billing_support_service.get_subscription_details", return_value=details):
        return client.request(method, path, json=body, headers=_super(super_token))


def _audit(db, lab, action):
    """The lab's audit entries for one action."""
    return db.query(AuditLog).filter(AuditLog.lab_id == lab.id, AuditLog.action == action).all()


class TestMarkInvoicePaid:
    """Recording a check or wire against an open invoice."""
    def _invoice(self, customer="cus_lab", status="open"):
        """An invoice of the lab's customer, open by default."""
        return _Obj(id="in_1", customer=customer, status=status, number="LAB-0001", amount_remaining=240000)

    def test_records_check_and_activates_lab(self, client, db, lab, admin_user, super_admin, super_token):
        _panel_lab(db, lab, "past_due")
        stripe_client = _panel_stripe()
        stripe_client.invoices.retrieve.return_value = self._invoice()
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/mark-paid", super_token,
                    {"invoice_id": "in_1", "method": "check", "reference": "Check 1042"})
        assert res.status_code == 200, res.text
        stripe_client.invoices.pay.assert_called_once()
        assert stripe_client.invoices.pay.call_args.kwargs["params"] == {"paid_out_of_band": True}
        db.refresh(lab)
        assert lab.billing_status == "active"
        [entry] = _audit(db, lab, "lab.invoice_marked_paid")
        assert entry.user_id == super_admin.id
        assert "Check 1042" in entry.note and "$2,400.00" in entry.note

    def test_refuses_another_customers_invoice(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "past_due")
        stripe_client = _panel_stripe()
        stripe_client.invoices.retrieve.return_value = self._invoice(customer="cus_other")
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/mark-paid", super_token,
                    {"invoice_id": "in_1", "method": "check", "reference": "1042"})
        assert res.status_code == 409
        stripe_client.invoices.pay.assert_not_called()
        assert not _audit(db, lab, "lab.invoice_marked_paid")

    def test_refuses_invoice_that_is_not_open(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.invoices.retrieve.return_value = self._invoice(status="paid")
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/mark-paid", super_token,
                    {"invoice_id": "in_1", "method": "wire", "reference": "FED123"})
        assert res.status_code == 409
        stripe_client.invoices.pay.assert_not_called()

    def test_lab_admin_is_refused(self, client, db, lab, admin_user, auth_headers):
        res = client.post(f"/api/labs/{lab.id}/billing-support/mark-paid", headers=auth_headers,
                          json={"invoice_id": "in_1", "method": "check", "reference": "1"})
        assert res.status_code == 403


class TestMoveRenewal:
    """Pushing a renewal later with free days, and the limits on it."""
    def _path(self, lab):
        """The move-renewal endpoint for the lab."""
        return f"/api/labs/{lab.id}/billing-support/move-renewal"

    def test_pushes_renewal_with_free_days(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        current = datetime.now(timezone.utc) + timedelta(days=100)
        stripe_client = _panel_stripe(_stripe_sub(period_end=int(current.timestamp())))
        new_date = current + timedelta(days=45)
        res = _call(client, stripe_client, "POST", self._path(lab), super_token, {"renews_at": new_date.isoformat()})
        assert res.status_code == 200, res.text
        params = stripe_client.subscriptions.update.call_args.kwargs["params"]
        assert params["trial_end"] == int(new_date.timestamp())
        assert params["proration_behavior"] == "none"
        assert params["trial_settings"] == {"end_behavior": {"missing_payment_method": "create_invoice"}}
        [entry] = _audit(db, lab, "lab.renewal_moved")
        assert new_date.date().isoformat() in entry.note

    def test_refuses_earlier_date(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        current = datetime.now(timezone.utc) + timedelta(days=100)
        stripe_client = _panel_stripe(_stripe_sub(period_end=int(current.timestamp())))
        res = _call(client, stripe_client, "POST", self._path(lab), super_token,
                    {"renews_at": (current - timedelta(days=5)).isoformat()})
        assert res.status_code == 409
        assert "only move a renewal later" in res.json()["detail"]
        stripe_client.subscriptions.update.assert_not_called()

    def test_refuses_more_than_a_year(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        current = datetime.now(timezone.utc) + timedelta(days=100)
        stripe_client = _panel_stripe(_stripe_sub(period_end=int(current.timestamp())))
        res = _call(client, stripe_client, "POST", self._path(lab), super_token,
                    {"renews_at": (current + timedelta(days=400)).isoformat()})
        assert res.status_code == 409
        stripe_client.subscriptions.update.assert_not_called()

    def test_refuses_unpaid_or_cancelling_labs(self, client, db, lab, admin_user, super_token):
        later = (datetime.now(timezone.utc) + timedelta(days=200)).isoformat()
        _panel_lab(db, lab, "past_due")
        res = _call(client, _panel_stripe(_stripe_sub("past_due")), "POST", self._path(lab), super_token, {"renews_at": later})
        assert res.status_code == 409
        _panel_lab(db, lab, "active")
        stripe_client = _panel_stripe(_stripe_sub(cancel_at_period_end=True))
        res = _call(client, stripe_client, "POST", self._path(lab), super_token, {"renews_at": later})
        assert res.status_code == 409
        stripe_client.subscriptions.update.assert_not_called()


class TestResumeAndCancel:
    """Undoing a scheduled cancellation, and cancelling at period end or now."""
    def test_undo_scheduled_cancellation(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe(_stripe_sub(cancel_at_period_end=True))
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/resume", super_token)
        assert res.status_code == 200, res.text
        assert stripe_client.subscriptions.update.call_args.kwargs["params"] == {"cancel_at_period_end": False}
        assert len(_audit(db, lab, "lab.subscription_resumed")) == 1

    def test_resume_refused_when_not_cancelling(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/resume", super_token)
        assert res.status_code == 409
        stripe_client.subscriptions.update.assert_not_called()

    def test_cancel_at_period_end_or_now(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        path = f"/api/labs/{lab.id}/billing-support/cancel"
        res = _call(client, stripe_client, "POST", path, super_token, {"at_period_end": True, "note": "Lab closing"})
        assert res.status_code == 200, res.text
        assert stripe_client.subscriptions.update.call_args.kwargs["params"]["cancel_at_period_end"] is True
        stripe_client.subscriptions.cancel.assert_not_called()
        res = _call(client, stripe_client, "POST", path, super_token, {"at_period_end": False, "note": "Chargeback"},
                    details={"status": "canceled", "current_period_end": None})
        assert res.status_code == 200
        stripe_client.subscriptions.cancel.assert_called_once()
        db.refresh(lab)
        assert lab.billing_status == "cancelled"
        assert lab.is_active is False
        assert len(_audit(db, lab, "lab.subscription_cancelled_by_admin")) == 2

    def test_cancel_refused_when_already_cancelled(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "cancelled")
        stripe_client = _panel_stripe(_stripe_sub("canceled"))
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/cancel", super_token,
                    {"at_period_end": False, "note": "x"})
        assert res.status_code == 409


class TestCreditAndRefund:
    """Account credit and refunds, limited to the lab's own customer and amounts."""
    def test_credit_goes_to_customer_balance(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/credit", super_token,
                    {"amount_cents": 20000, "note": "Outage in March", "request_id": str(uuid.uuid4())})
        assert res.status_code == 200, res.text
        args = stripe_client.customers.balance_transactions.create.call_args
        assert args.args[0] == "cus_lab"
        assert args.kwargs["params"]["amount"] == -20000
        assert res.json()["credit_cents"] == 5000
        assert "$200.00" in _audit(db, lab, "lab.credit_added")[0].note

    def test_credit_over_limit_refused(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/credit", super_token,
                    {"amount_cents": 1_000_001, "note": "typo", "request_id": str(uuid.uuid4())})
        assert res.status_code == 409
        stripe_client.customers.balance_transactions.create.assert_not_called()

    def _charge(self, customer="cus_lab", refunded=0):
        """A $2,400 card payment by the lab's customer, partly refunded if asked."""
        return _Obj(id="ch_1", customer=customer, amount=240000, amount_refunded=refunded, status="succeeded")

    def test_partial_refund(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.charges.retrieve.return_value = self._charge(refunded=100000)
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/refund", super_token,
                    {"charge_id": "ch_1", "amount_cents": 140000, "note": "Prorated refund",
                     "request_id": str(uuid.uuid4())})
        assert res.status_code == 200, res.text
        assert stripe_client.refunds.create.call_args.kwargs["params"]["amount"] == 140000
        assert len(_audit(db, lab, "lab.payment_refunded")) == 1
        db.refresh(lab)
        assert lab.billing_status == "active"

    def test_refund_more_than_left_refused(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.charges.retrieve.return_value = self._charge(refunded=100000)
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/refund", super_token,
                    {"charge_id": "ch_1", "amount_cents": 140001, "note": "x", "request_id": str(uuid.uuid4())})
        assert res.status_code == 409
        stripe_client.refunds.create.assert_not_called()

    def test_refund_of_another_customers_payment_refused(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.charges.retrieve.return_value = self._charge(customer="cus_other")
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/refund", super_token,
                    {"charge_id": "ch_1", "amount_cents": 100, "note": "x", "request_id": str(uuid.uuid4())})
        assert res.status_code == 409
        stripe_client.refunds.create.assert_not_called()
        assert not _audit(db, lab, "lab.payment_refunded")

    def test_two_equal_credits_both_reach_stripe(self, client, db, lab, admin_user, super_token):
        """A second, deliberate credit of the same amount must not be swallowed by Stripe's replay."""
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        for request_id in (first, second, second):
            res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/credit", super_token,
                        {"amount_cents": 10000, "note": "Goodwill", "request_id": request_id})
            assert res.status_code == 200, res.text
        keys = [c.kwargs["options"]["idempotency_key"] for c in stripe_client.customers.balance_transactions.create.call_args_list]
        assert keys[0] != keys[1]
        assert keys[1] == keys[2]  # a resent form is the same credit

    def test_two_equal_partial_refunds_both_reach_stripe(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.charges.retrieve.return_value = self._charge()
        for _ in range(2):
            res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/refund", super_token,
                        {"charge_id": "ch_1", "amount_cents": 5000, "note": "x", "request_id": str(uuid.uuid4())})
            assert res.status_code == 200, res.text
        keys = {c.kwargs["options"]["idempotency_key"] for c in stripe_client.refunds.create.call_args_list}
        assert len(keys) == 2

    def test_credit_without_request_id_refused(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        res = _call(client, stripe_client, "POST", f"/api/labs/{lab.id}/billing-support/credit", super_token,
                    {"amount_cents": 10000, "note": "x"})
        assert res.status_code == 422
        stripe_client.customers.balance_transactions.create.assert_not_called()


class TestRestartBilling:
    """Restarting a cancelled lab, by emailed invoice or with a check already received."""
    def _restart(self, client, db, lab, super_token, stripe_client, body, details=None):
        """Call admin-subscribe with Stripe faked; returns the response and the subscription-creation mock."""
        from app.core.config import settings
        details = details or {"status": "active", "latest_invoice_status": "paid", "current_period_end": None}
        with patch("app.routers.labs.app_settings.STRIPE_SECRET_KEY", "sk_test"), \
                patch.object(settings, "STRIPE_SECRET_KEY", "sk_test_x"), \
                patch.object(settings, "STRIPE_ENTERPRISE_PRICE_ID", "price_ent"), \
                patch("app.services.billing_support_service.create_invoice_subscription", return_value="sub_new") as create, \
                patch("app.services.billing_support_service.get_stripe_client", return_value=stripe_client), \
                patch("app.services.billing_support_service.get_subscription_details", return_value=details):
            res = client.post(f"/api/labs/{lab.id}/admin-subscribe", json=body, headers=_super(super_token))
        return res, create

    def test_paid_restart_records_check_without_emailing_invoice(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "cancelled")
        stripe_client = _panel_stripe()
        res, create = self._restart(client, db, lab, super_token, stripe_client,
                                    {"plan_tier": "standard", "paid_method": "check", "paid_reference": "Check 77"})
        assert res.status_code == 200, res.text
        assert create.call_args.kwargs["send"] is False
        assert stripe_client.invoices.pay.call_args.args[0] == "in_first"
        db.refresh(lab)
        assert lab.billing_status == "active"
        assert lab.is_active is True
        assert "Check 77" in _audit(db, lab, "lab.admin_subscribed")[0].note

    def test_paid_restart_without_first_invoice_refused(self, client, db, lab, admin_user, super_token):
        """If Stripe returns no first invoice, say so instead of marking nothing paid."""
        _panel_lab(db, lab, "cancelled")
        sub = _stripe_sub()
        sub["latest_invoice"] = None
        stripe_client = _panel_stripe(sub)
        res, _ = self._restart(client, db, lab, super_token, stripe_client,
                               {"plan_tier": "standard", "paid_method": "check", "paid_reference": "Check 77"})
        assert res.status_code == 409
        stripe_client.invoices.update.assert_not_called()
        stripe_client.invoices.pay.assert_not_called()
        assert not _audit(db, lab, "lab.admin_subscribed")

    def test_restart_bills_the_labs_sister_sites(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "cancelled")
        db.add(Lab(name="Sister Site", billed_with_lab_id=lab.id))
        db.commit()
        res, create = self._restart(client, db, lab, super_token, _panel_stripe(), {"plan_tier": "standard"})
        assert res.status_code == 200, res.text
        assert create.call_args.kwargs["site_count"] == 1

    def test_unpaid_restart_emails_invoice(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "cancelled")
        stripe_client = _panel_stripe()
        res, create = self._restart(client, db, lab, super_token, stripe_client, {"plan_tier": "enterprise"})
        assert res.status_code == 200, res.text
        assert create.call_args.kwargs["send"] is True
        stripe_client.invoices.pay.assert_not_called()
        db.refresh(lab)
        assert lab.billing_status == "invoice_pending"
        assert lab.plan_tier == "enterprise"

    def test_paid_restart_needs_reference(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "cancelled")
        res, create = self._restart(client, db, lab, super_token, _panel_stripe(),
                                    {"plan_tier": "standard", "paid_method": "check", "paid_reference": " "})
        assert res.status_code == 409
        create.assert_not_called()

    def test_restart_refused_for_running_lab(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "active")
        res, create = self._restart(client, db, lab, super_token, _panel_stripe(), {"plan_tier": "standard"})
        assert res.status_code == 409
        create.assert_not_called()


class TestExtendStripeTrial:
    """Extending a Stripe trial from the Labs page, and the dates it refuses."""
    def _patch(self, client, lab, super_token, when):
        """Set the lab's trial end as the super admin with Stripe's trial update faked."""
        with patch("app.services.stripe_service.extend_trial") as extend:
            res = client.patch(f"/api/labs/{lab.id}/trial", json={"trial_ends_at": when.isoformat()},
                               headers=_super(super_token))
        return res, extend

    def test_extends_running_trial_in_stripe(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "trial")
        when = datetime.now(timezone.utc) + timedelta(days=20)
        res, extend = self._patch(client, lab, super_token, when)
        assert res.status_code == 200, res.text
        assert extend.call_args.args[2] == when
        assert len(_audit(db, lab, "lab.trial_updated")) == 1

    def test_refuses_paid_lab_and_out_of_range_dates(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab, "active")
        res, extend = self._patch(client, lab, super_token, datetime.now(timezone.utc) + timedelta(days=20))
        assert res.status_code == 409
        _panel_lab(db, lab, "trial")
        for when in (datetime.now(timezone.utc) - timedelta(days=1), datetime.now(timezone.utc) + timedelta(days=91)):
            res, extend = self._patch(client, lab, super_token, when)
            assert res.status_code == 400
            extend.assert_not_called()


class TestOverview:
    """What the billing panel reads from Stripe."""
    def test_shows_live_billing(self, client, db, lab, admin_user, super_token):
        _panel_lab(db, lab)
        stripe_client = _panel_stripe()
        stripe_client.invoices.list.return_value = _Obj(data=[_Obj(
            id="in_1", number="LAB-1", status="open", created=1, due_date=2, total=240000,
            amount_remaining=240000, hosted_invoice_url="https://invoice.stripe.com/i/x", billing_reason="subscription_cycle",
        )])
        res = _call(client, stripe_client, "GET", f"/api/labs/{lab.id}/billing-support", super_token)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["credit_cents"] == 5000
        assert body["subscription"]["status"] == "active"
        assert body["subscription"]["free_days"] is False
        assert body["invoices"][0]["number"] == "LAB-1"
        assert body["customer_dashboard_url"] == "https://dashboard.stripe.com/test/customers/cus_lab"

    def test_lab_without_stripe_customer(self, client, db, lab, admin_user, super_token):
        res = _call(client, _panel_stripe(), "GET", f"/api/labs/{lab.id}/billing-support", super_token)
        assert res.status_code == 409
