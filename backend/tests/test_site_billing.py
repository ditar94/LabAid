"""Stripe side of extra sites: the site line item beside the plan item."""

import uuid

import pytest

from app.core.config import settings
from app.models.models import Lab
from app.services import stripe_service

YEARLY, MONTHLY = "price_std_year", "price_std_month"
SITE_YEARLY, SITE_MONTHLY = "price_site_year", "price_site_month"


def _sub(items, status="active", collection="charge_automatically"):
    """A fake Stripe subscription with a plan item and an optional site item."""
    return {
        "id": "sub_1", "status": status, "collection_method": collection,
        "items": {"data": [
            {"id": f"si_{n}", "price": {"id": price}, "quantity": qty} for n, (price, qty) in enumerate(items)
        ]},
    }


class FakeSubscriptions:
    """Records subscription updates instead of calling Stripe."""
    def __init__(self, sub):
        self.sub, self.updates = sub, []

    def retrieve(self, sub_id, params=None):
        """Return the stored fake subscription."""
        return self.sub

    def update(self, sub_id, params=None, options=None):
        """Record the update so tests can check site quantities and proration."""
        self.updates.append(params)


@pytest.fixture()
def stripe(monkeypatch):
    """Point the Stripe client at a fake and configure the site prices."""
    for key, value in {
        "STRIPE_SECRET_KEY": "sk_test_dummy", "STRIPE_PRICE_ID": YEARLY, "STRIPE_MONTHLY_PRICE_ID": MONTHLY,
        "STRIPE_SITE_PRICE_ID": SITE_YEARLY, "STRIPE_SITE_MONTHLY_PRICE_ID": SITE_MONTHLY,
    }.items():
        monkeypatch.setattr(settings, key, value)

    def install(sub):
        subs = FakeSubscriptions(sub)
        client = type("Client", (), {"subscriptions": subs})()
        monkeypatch.setattr(stripe_service, "get_stripe_client", lambda: client)
        return subs

    return install


@pytest.fixture()
def payer():
    """A paying lab with a Stripe subscription, not saved to the database."""
    return Lab(id=uuid.uuid4(), name="Main Lab", stripe_subscription_id="sub_1")


def test_plan_item_is_found_whatever_the_item_order(stripe):
    assert stripe_service._get_subscription_item_and_price(_sub([(SITE_YEARLY, 2), (YEARLY, 1)])) == ("si_1", YEARLY)
    assert stripe_service._get_site_item(_sub([(SITE_YEARLY, 2), (YEARLY, 1)])) == ("si_0", SITE_YEARLY, 2)


def test_first_site_adds_an_item_at_the_plans_interval(stripe, payer):
    subs = stripe(_sub([(MONTHLY, 1)]))
    stripe_service.sync_site_items(payer, 1)
    params = subs.updates[0]
    assert params["items"] == [{"price": SITE_MONTHLY, "quantity": 1}]
    assert params["proration_behavior"] == "always_invoice"
    assert params["payment_behavior"] == "error_if_incomplete"


def test_another_site_raises_the_quantity(stripe, payer):
    subs = stripe(_sub([(YEARLY, 1), (SITE_YEARLY, 1)]))
    stripe_service.sync_site_items(payer, 2)
    assert subs.updates[0]["items"] == [{"id": "si_1", "quantity": 2}]


def test_last_site_removed_deletes_the_item(stripe, payer):
    subs = stripe(_sub([(YEARLY, 1), (SITE_YEARLY, 1)]))
    stripe_service.sync_site_items(payer, 0)
    assert subs.updates[0]["items"] == [{"id": "si_1", "deleted": True}]


def test_trial_adds_sites_without_charging(stripe, payer):
    subs = stripe(_sub([(YEARLY, 1)], status="trialing"))
    stripe_service.sync_site_items(payer, 1)
    assert subs.updates[0]["proration_behavior"] == "none"
    assert "payment_behavior" not in subs.updates[0]


def test_matching_count_makes_no_call(stripe, payer):
    subs = stripe(_sub([(YEARLY, 1), (SITE_YEARLY, 2)]))
    stripe_service.sync_site_items(payer, 2)
    assert subs.updates == []


def test_switch_to_annual_moves_sites_too(stripe, payer):
    payer.billing_status = "active"
    payer.cancel_at_period_end = False
    subs = stripe(_sub([(MONTHLY, 1), (SITE_MONTHLY, 2)]))
    stripe_service.switch_to_annual(payer)
    assert subs.updates[0]["items"] == [
        {"id": "si_0", "price": YEARLY},
        {"id": "si_1", "price": SITE_YEARLY, "quantity": 2},
    ]


def test_new_subscription_lines_include_sites(stripe):
    assert stripe_service.site_line_items(0, YEARLY) == []
    assert stripe_service.site_line_items(2, YEARLY) == [{"price": SITE_YEARLY, "quantity": 2}]
    assert stripe_service.site_line_items(1, MONTHLY) == [{"price": SITE_MONTHLY, "quantity": 1}]


def test_billing_metrics_reads_the_plan_not_the_site_item(stripe):
    from app.services.billing_metrics_service import _price

    sub = _sub([(SITE_YEARLY, 2), (YEARLY, 1)])
    assert _price(sub)["id"] == YEARLY
