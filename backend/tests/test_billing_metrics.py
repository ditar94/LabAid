"""Tests for the super admin billing metrics (MRR, churn, trial cohorts, renewals).

Subscriptions are plain dicts shaped like Stripe API 2026-02-25.clover
objects: periods live on the items, and prices carry their recurring interval.
"""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from app.models.models import Lab
from app.services import billing_metrics_service
from app.services.billing_metrics_service import compute_metrics, monthly_amount_cents

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
YEARLY = {"id": "price_year", "unit_amount": 240000, "currency": "usd", "recurring": {"interval": "year", "interval_count": 1}}
MONTHLY = {"id": "price_month", "unit_amount": 24900, "currency": "usd", "recurring": {"interval": "month", "interval_count": 1}}


def ts(moment: datetime) -> int:
    """A datetime as the Unix timestamp Stripe uses."""
    return int(moment.timestamp())


def sub(sub_id, customer, status, price=YEARLY, trial_start=None, trial_end=None, start=None,
        ended=None, period_end=None, collection_method="charge_automatically", cancel_at_period_end=False):
    """Build a Stripe-shaped subscription dict."""
    start = start or trial_start or NOW - timedelta(days=60)
    return {
        "id": sub_id,
        "customer": customer,
        "status": status,
        "start_date": ts(start),
        "created": ts(start),
        "trial_start": ts(trial_start) if trial_start else None,
        "trial_end": ts(trial_end) if trial_end else None,
        "ended_at": ts(ended) if ended else None,
        "collection_method": collection_method,
        "cancel_at_period_end": cancel_at_period_end,
        "cancel_at": None,
        "items": {"data": [{
            "id": f"si_{sub_id}",
            "quantity": 1,
            "price": price,
            "current_period_end": ts(period_end) if period_end else None,
        }]},
    }


LABS = {f"cus_{n}": (str(uuid.uuid4()), f"Lab {n}") for n in "ABCDEFGH"}


class TestMonthlyAmount:
    """A yearly price counts as one twelfth per month; a monthly price as itself."""
    def test_yearly_price_is_divided_by_twelve(self):
        assert monthly_amount_cents(sub("s", "cus_A", "active", price=YEARLY)) == 20000

    def test_monthly_price_is_unchanged(self):
        assert monthly_amount_cents(sub("s", "cus_A", "active", price=MONTHLY)) == 24900


class TestMrr:
    """Monthly recurring revenue counts active and past-due subscriptions linked to a lab,
    not trials or cancelled ones.
    """
    def test_counts_active_and_past_due_but_not_trials_or_cancelled(self):
        subs = [
            sub("s1", "cus_A", "active", price=YEARLY),
            sub("s2", "cus_B", "past_due", price=MONTHLY),
            sub("s3", "cus_C", "trialing", trial_start=NOW - timedelta(days=2), trial_end=NOW + timedelta(days=5)),
            sub("s4", "cus_D", "canceled", start=NOW - timedelta(days=90), ended=NOW - timedelta(days=10)),
            sub("s5", "cus_E", "incomplete_expired"),
        ]
        m = compute_metrics(subs, LABS, NOW)
        assert m["mrr_cents"] == 20000 + 24900
        assert m["arr_cents"] == (20000 + 24900) * 12
        assert m["paying_labs"] == 2

    def test_customers_without_a_lab_are_left_out(self):
        m = compute_metrics([sub("s1", "cus_unknown", "active")], LABS, NOW)
        assert m["mrr_cents"] == 0
        assert m["paying_labs"] == 0


class TestTrendAndChurn:
    """New and lost revenue by month, churn rates, revenue at risk and the plan mix."""
    def test_new_and_lost_revenue_and_churn_rates(self):
        subs = [
            # Paying all along.
            sub("keep", "cus_A", "active", price=MONTHLY, start=NOW - timedelta(days=200)),
            # Started paying 10 days ago.
            sub("new", "cus_B", "active", price=YEARLY, start=NOW - timedelta(days=10)),
            # Paid for months, cancelled 5 days ago and said it was too expensive.
            {**sub("gone", "cus_C", "canceled", price=MONTHLY, start=NOW - timedelta(days=200),
                   ended=NOW - timedelta(days=5)),
             "cancellation_details": {"reason": "cancellation_requested", "feedback": "too_expensive"}},
            # Card failed and Stripe cancelled it 50 days ago.
            {**sub("failed", "cus_D", "canceled", price=MONTHLY, start=NOW - timedelta(days=200),
                   ended=NOW - timedelta(days=50)),
             "cancellation_details": {"reason": "payment_failed"}},
        ]
        m = compute_metrics(subs, LABS, NOW)
        churn = m["churn"]
        assert (churn["labs_at_start"], churn["churned_labs"], churn["new_labs"]) == (2, 1, 1)
        assert churn["churned_mrr_cents"] == 24900
        assert churn["new_mrr_cents"] == 20000
        assert churn["logo_churn_rate"] == 50
        assert churn["revenue_churn_rate"] == 50
        assert {r["reason"]: r["labs"] for r in m["cancellation_reasons"]} == {
            "too_expensive": 1, "payment_failed": 1,
        }
        assert m["arpa_cents"] == (24900 + 20000) // 2

        trend = {p["month"]: p for p in m["trend"]}
        assert len(m["trend"]) == 12
        assert trend["2026-12"]["mrr_cents"] == 24900 + 20000
        assert (trend["2026-12"]["new_labs"], trend["2026-12"]["churned_labs"]) == (0, 0)
        assert (trend["2026-11"]["new_labs"], trend["2026-11"]["churned_labs"]) == (1, 1)
        assert trend["2026-10"]["churned_mrr_cents"] == 24900

    def test_revenue_at_risk_and_plan_mix(self):
        subs = [
            sub("pd", "cus_A", "past_due", price=MONTHLY),
            sub("cx", "cus_B", "active", price=YEARLY, cancel_at_period_end=True),
            sub("ok", "cus_C", "active", price=YEARLY),
        ]
        m = compute_metrics(subs, LABS, NOW)
        assert m["at_risk"] == {
            "past_due": {"labs": 1, "mrr_cents": 24900},
            "cancelling": {"labs": 1, "mrr_cents": 20000},
        }
        assert {(p["interval"], p["labs"], p["mrr_cents"]) for p in m["plans"]} == {
            ("year", 2, 40000), ("month", 1, 24900),
        }


class TestTrialCohorts:
    """Trial outcomes by start month, following the customer across subscriptions, for the
    last twelve months.
    """
    def test_trial_outcomes_follow_the_customer_not_the_subscription(self):
        started = NOW - timedelta(days=20)
        subs = [
            # Upgraded through Checkout: the trial sub was cancelled mid-trial and a paid one started.
            sub("a_trial", "cus_A", "canceled", trial_start=started, trial_end=started + timedelta(days=7),
                ended=started + timedelta(days=3)),
            sub("a_paid", "cus_A", "active", start=started + timedelta(days=3)),
            # Trial ran out with no card.
            sub("b_trial", "cus_B", "canceled", trial_start=started, trial_end=started + timedelta(days=7),
                ended=started + timedelta(days=7)),
            # Converted on the same subscription, then cancelled later.
            sub("c", "cus_C", "canceled", trial_start=started, trial_end=started + timedelta(days=7),
                ended=started + timedelta(days=15)),
            # Still in trial, ending in three days.
            sub("d", "cus_D", "trialing", trial_start=NOW - timedelta(days=1), trial_end=NOW + timedelta(days=3)),
        ]
        m = compute_metrics(subs, LABS, NOW)
        trials = m["trials"]
        assert trials["active"] == 1
        assert trials["ending_7d"] == 1
        assert trials["converted"] == 2
        assert trials["expired"] == 1
        assert trials["conversion_rate"] == pytest.approx(200 / 3)
        nov = next(c for c in trials["cohorts"] if c["month"] == "2026-11")
        assert (nov["started"], nov["converted"], nov["expired"], nov["still_paying"]) == (3, 2, 1, 1)
        dec = next(c for c in trials["cohorts"] if c["month"] == "2026-12")
        assert (dec["started"], dec["in_trial"], dec["conversion_rate"]) == (1, 1, None)

    def test_cohorts_older_than_twelve_months_are_dropped(self):
        old = NOW - timedelta(days=400)
        subs = [sub("o", "cus_A", "canceled", trial_start=old, trial_end=old + timedelta(days=7),
                    ended=old + timedelta(days=7))]
        m = compute_metrics(subs, LABS, NOW)
        assert m["trials"]["cohorts"] == []


class TestRenewals:
    """Paying subscriptions that renew in the next ninety days."""
    def test_lists_paying_subscriptions_renewing_within_ninety_days(self):
        subs = [
            sub("r1", "cus_A", "active", price=MONTHLY, period_end=NOW + timedelta(days=10)),
            sub("r2", "cus_B", "active", price=YEARLY, period_end=NOW + timedelta(days=45),
                collection_method="send_invoice", cancel_at_period_end=True),
            sub("r3", "cus_C", "active", period_end=NOW + timedelta(days=200)),
            sub("r4", "cus_D", "trialing", trial_start=NOW - timedelta(days=1), trial_end=NOW + timedelta(days=6),
                period_end=NOW + timedelta(days=6)),
        ]
        renewals = compute_metrics(subs, LABS, NOW)["renewals"]
        assert [r["lab_name"] for r in renewals] == ["Lab A", "Lab B"]
        first, second = renewals
        assert (first["amount_cents"], first["interval"], first["payment_method"], first["will_cancel"]) == (
            24900, "month", "card", False,
        )
        assert (second["amount_cents"], second["interval"], second["payment_method"], second["will_cancel"]) == (
            240000, "year", "invoice", True,
        )


class TestEndpoint:
    """The super admin revenue endpoint: real labs only, refused for lab admins, unavailable
    without Stripe, and cached until refreshed.
    """
    @pytest.fixture(autouse=True)
    def _clear_cache(self):
        """Empty the metrics cache before and after each test so results don't leak between tests."""
        billing_metrics_service._cache.clear()
        yield
        billing_metrics_service._cache.clear()

    def _mock_client(self, subs):
        """A Stripe client mock that lists the given subscriptions."""
        client = MagicMock()
        stripe_objs = [MagicMock(to_dict=MagicMock(return_value=s)) for s in subs]
        client.subscriptions.list.return_value.auto_paging_iter.return_value = stripe_objs
        return client

    def test_super_admin_sees_real_labs_but_not_demo_labs(self, client, db, super_token):
        real = Lab(id=uuid.uuid4(), name="Real Lab", stripe_customer_id="cus_real", settings={})
        demo = Lab(id=uuid.uuid4(), name="Demo Lab", stripe_customer_id="cus_demo", is_demo=True, settings={})
        db.add_all([real, demo])
        db.commit()
        future = datetime.now(timezone.utc) + timedelta(days=20)
        stripe_client = self._mock_client([
            sub("s1", "cus_real", "active", price=MONTHLY, period_end=future),
            sub("s2", "cus_demo", "active", price=MONTHLY, period_end=future),
        ])
        with patch.object(billing_metrics_service.settings, "STRIPE_SECRET_KEY", "sk_test_x"), \
                patch("app.services.billing_metrics_service.get_stripe_client", return_value=stripe_client):
            resp = client.get("/api/admin/billing-metrics", headers={"Authorization": f"Bearer {super_token}"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["stripe_available"] is True
        assert body["mrr_cents"] == 24900
        assert [r["lab_name"] for r in body["renewals"]] == ["Real Lab"]

    def test_lab_admin_is_refused(self, client, auth_headers):
        assert client.get("/api/admin/billing-metrics", headers=auth_headers).status_code == 403

    def test_reports_unavailable_without_stripe(self, client, super_token):
        with patch.object(billing_metrics_service.settings, "STRIPE_SECRET_KEY", None):
            resp = client.get("/api/admin/billing-metrics", headers={"Authorization": f"Bearer {super_token}"})
        assert resp.status_code == 200
        assert resp.json()["stripe_available"] is False

    def test_results_are_cached_until_refresh(self, db):
        stripe_client = self._mock_client([])
        with patch.object(billing_metrics_service.settings, "STRIPE_SECRET_KEY", "sk_test_x"), \
                patch("app.services.billing_metrics_service.get_stripe_client", return_value=stripe_client):
            billing_metrics_service.get_billing_metrics(db)
            billing_metrics_service.get_billing_metrics(db)
            assert stripe_client.subscriptions.list.call_count == 1
            billing_metrics_service.get_billing_metrics(db, refresh=True)
            assert stripe_client.subscriptions.list.call_count == 2
