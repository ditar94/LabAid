"""A lab admin opening a sister site without contacting support."""

import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import AuditLog, Lab, Organization, StorageUnit, User, UserRole


def _headers(user):
    """Bearer header for this user in their own lab."""
    token = create_access_token({"sub": str(user.id), "lab_id": str(user.lab_id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


def _add(client, headers, name="Riverside North"):
    """Call the add-a-site endpoint as this user."""
    return client.post("/api/organizations/sites", json={"name": name}, headers=headers)


def test_admin_adds_a_site_and_can_switch_to_it(client, db, lab, admin_user, auth_headers):
    lab.settings = {"qc_doc_required": True, "storage_enabled": False, "sso_enabled": True, "setup_complete": True}
    db.commit()
    res = _add(client, auth_headers)
    assert res.status_code == 201, res.text
    site = db.get(Lab, uuid.UUID(res.json()["lab_id"]))
    db.refresh(lab)
    assert site.name == "Riverside North"
    assert lab.organization_id is not None and site.organization_id == lab.organization_id
    # Lab habits carry over; sign-in and setup state don't.
    assert site.settings == {"qc_doc_required": True, "storage_enabled": False}
    assert db.query(StorageUnit).filter(StorageUnit.lab_id == site.id).count() == 1

    seat = db.query(User).filter(User.lab_id == site.id).one()
    assert seat.primary_user_id == admin_user.id
    assert seat.role == UserRole.LAB_ADMIN

    switch = client.post("/api/auth/switch-lab", json={"lab_id": str(site.id)}, headers=auth_headers)
    assert switch.status_code == 200, switch.text


def test_second_site_joins_the_existing_organization(client, db, lab, auth_headers):
    first = _add(client, auth_headers, "Site Two").json()
    second = _add(client, auth_headers, "Site Three").json()
    orgs = {db.get(Lab, uuid.UUID(s["lab_id"])).organization_id for s in (first, second)}
    db.refresh(lab)
    assert orgs == {lab.organization_id}
    assert db.query(Organization).count() == 1


def test_organization_name_avoids_a_taken_one(client, db, lab, auth_headers):
    db.add(Organization(id=uuid.uuid4(), name=lab.name))
    db.commit()
    assert _add(client, auth_headers).status_code == 201
    db.refresh(lab)
    assert db.get(Organization, lab.organization_id).name == f"{lab.name} (2)"


def test_adding_a_site_is_audited_in_both_labs(client, db, lab, admin_user, auth_headers):
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    here = db.query(AuditLog).filter(AuditLog.action == "lab.site_added").one()
    assert here.lab_id == lab.id and here.entity_id == site_id and here.user_id == admin_user.id
    created = db.query(AuditLog).filter(AuditLog.action == "lab.created", AuditLog.lab_id == site_id).one()
    assert created.user_id == admin_user.id
    assert db.query(AuditLog).filter(AuditLog.action == "lab.organization_changed", AuditLog.lab_id == lab.id).count() == 1
    assert db.query(AuditLog).filter(AuditLog.action == "user.seat_added", AuditLog.lab_id == site_id).count() == 1


@pytest.mark.parametrize("role", [UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY])
def test_only_lab_admins_can_add_a_site(client, db, lab, role):
    user = User(
        id=uuid.uuid4(), lab_id=lab.id, email=f"{role.value}@test.com",
        hashed_password=hash_password("password123"), full_name="Someone",
        role=role, is_active=True, must_change_password=False,
    )
    db.add(user)
    db.commit()
    assert _add(client, _headers(user)).status_code == 403
    assert db.query(Lab).count() == 1


def test_site_name_must_be_unused(client, db, lab, auth_headers):
    db.add(Lab(id=uuid.uuid4(), name="Taken Lab", is_active=True, settings={}))
    db.commit()
    assert _add(client, auth_headers, "TAKEN LAB").status_code == 409
    assert _add(client, auth_headers, "   ").status_code == 400
    assert db.query(Lab).count() == 2


def test_demo_lab_cannot_add_a_site(client, db, lab, auth_headers):
    lab.is_demo = True
    db.commit()
    assert _add(client, auth_headers).status_code == 403
    assert db.query(Lab).count() == 1


def test_site_added_from_a_sister_seat_links_to_the_home_login(client, db, lab, admin_user, auth_headers):
    """An admin working in a sister lab adds another site: the new seat hangs off their one login."""
    sister_id = uuid.UUID(_add(client, auth_headers, "Site Two").json()["lab_id"])
    seat = db.query(User).filter(User.lab_id == sister_id).one()
    third_id = uuid.UUID(_add(client, _headers(seat), "Site Three").json()["lab_id"])
    third_seat = db.query(User).filter(User.lab_id == third_id).one()
    assert third_seat.primary_user_id == admin_user.id


# ── Billing: sites ride on the paying lab's subscription ─────────────────────


@pytest.fixture()
def synced(monkeypatch):
    """Record the site counts sent to Stripe instead of calling it."""
    from app.services import stripe_service

    calls = []
    monkeypatch.setattr(stripe_service, "sync_site_items", lambda lab, count: calls.append((lab.id, count)))
    return calls


def test_new_site_is_billed_on_the_adding_labs_subscription(client, db, lab, auth_headers, synced):
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    assert db.get(Lab, site_id).billed_with_lab_id == lab.id
    assert synced == [(lab.id, 1)]
    _add(client, auth_headers, "Site Three")
    assert synced[-1] == (lab.id, 2)


def test_site_added_from_a_site_is_billed_to_the_original_lab(client, db, lab, auth_headers, synced):
    sister_id = uuid.UUID(_add(client, auth_headers, "Site Two").json()["lab_id"])
    seat = db.query(User).filter(User.lab_id == sister_id).one()
    third_id = uuid.UUID(_add(client, _headers(seat), "Site Three").json()["lab_id"])
    assert db.get(Lab, third_id).billed_with_lab_id == lab.id
    assert synced[-1] == (lab.id, 2)


def test_fourth_site_needs_an_enterprise_quote(client, db, lab, auth_headers, synced):
    _add(client, auth_headers, "Site Two")
    _add(client, auth_headers, "Site Three")
    res = _add(client, auth_headers, "Site Four")
    assert res.status_code == 409
    assert "Enterprise" in res.json()["detail"]
    assert db.query(Lab).filter(Lab.billed_with_lab_id == lab.id).count() == 2


def test_cancelled_lab_cannot_add_a_site(client, db, lab, auth_headers, synced):
    lab.billing_status = "cancelled"
    db.commit()
    assert _add(client, auth_headers).status_code == 409
    assert db.query(Lab).count() == 1 and synced == []


def test_stripe_failure_leaves_no_site_behind(client, db, lab, auth_headers, monkeypatch):
    from stripe._error import CardError

    from app.services import stripe_service

    def decline(lab, count):
        raise CardError("Your card was declined.", None, "card_declined")

    monkeypatch.setattr(stripe_service, "sync_site_items", decline)
    res = _add(client, auth_headers)
    assert res.status_code == 402
    assert db.query(Lab).count() == 1
    assert db.query(AuditLog).filter(AuditLog.action == "lab.site_added").count() == 0


def test_site_follows_the_paying_labs_billing_status(client, db, lab, auth_headers, synced):
    from datetime import datetime, timedelta, timezone

    from app.core.cache import suspension_cache

    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    seat = db.query(User).filter(User.lab_id == site_id).one()
    new_antibody = {"target": "CD3", "fluorochrome": "FITC"}

    lab.billing_status = "trial"
    lab.trial_ends_at = datetime.now(timezone.utc) + timedelta(days=5)
    db.commit()
    suspension_cache.clear()
    res = client.post("/api/antibodies/", json=new_antibody, headers=_headers(seat))
    assert "trial" not in res.json().get("detail", "")

    lab.trial_ends_at = datetime.now(timezone.utc) - timedelta(days=1)
    db.commit()
    suspension_cache.clear()
    res = client.post("/api/antibodies/", json=new_antibody, headers=_headers(seat))
    assert res.status_code == 403
    assert "trial has expired" in res.json()["detail"]


def test_site_shows_who_pays_and_payer_lists_its_sites(client, db, lab, auth_headers, synced):
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    seat = db.query(User).filter(User.lab_id == site_id).one()
    site_billing = client.get("/api/labs/billing/status", headers=_headers(seat)).json()
    assert site_billing["billed_with_lab_name"] == lab.name
    boot = client.get("/api/bootstrap", headers=_headers(seat)).json()
    assert boot["lab_settings"]["billed_with_lab_name"] == lab.name
    payer_billing = client.get("/api/labs/billing/status", headers=auth_headers).json()
    assert payer_billing["billed_with_lab_name"] is None
    assert payer_billing["extra_sites"] == ["Riverside North"]


@pytest.mark.parametrize("method,path,body", [
    ("POST", "/api/labs/billing/checkout", {"success_url": "https://labaid.io/x", "cancel_url": "https://labaid.io/y"}),
    ("POST", "/api/labs/billing/portal", {"return_url": "https://labaid.io/billing"}),
    ("POST", "/api/labs/billing/invoice", {"billing_email": "pay@test.com"}),
    ("PATCH", "/api/labs/billing/payment-method", {}),
    ("POST", "/api/labs/billing/switch-to-annual", None),
    ("POST", "/api/labs/billing/upgrade/preview", None),
    ("POST", "/api/labs/billing/upgrade/confirm", None),
])
def test_billing_changes_are_refused_in_a_site(client, db, lab, auth_headers, synced, monkeypatch, method, path, body):
    from app.core.config import settings

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_dummy")
    monkeypatch.setattr(settings, "STRIPE_ENTERPRISE_PRICE_ID", "price_enterprise")
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    seat = db.query(User).filter(User.lab_id == site_id).one()
    res = client.request(method, path, json=body, headers=_headers(seat))
    assert res.status_code == 409, res.text
    assert lab.name in res.json()["detail"]


def test_checkout_from_the_paying_lab_bills_its_sites(client, db, lab, auth_headers, synced, monkeypatch):
    from app.core.config import settings
    from app.services import stripe_service

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_dummy")
    monkeypatch.setattr(settings, "STRIPE_PRICE_ID", "price_std_year")
    seen = {}

    def fake_checkout(db, lab, success_url, cancel_url, **kwargs):
        seen.update(kwargs)
        return "https://checkout.stripe.com/x"

    monkeypatch.setattr(stripe_service, "create_checkout_session", fake_checkout)
    _add(client, auth_headers, "Site Two")
    res = client.post(
        "/api/labs/billing/checkout",
        json={"success_url": "https://labaid.io/x", "cancel_url": "https://labaid.io/y"}, headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    assert seen["site_count"] == 1


def test_deleting_a_site_takes_it_off_the_bill(client, db, lab, auth_headers, synced, monkeypatch):
    from datetime import datetime, timezone

    from app.routers import labs as labs_router

    # The real soft delete runs Postgres-only SQL; only its effect on billing matters here.
    monkeypatch.setattr(labs_router, "_soft_delete_lab", lambda db, lab: setattr(lab, "deleted_at", datetime.now(timezone.utc)))

    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    site = db.get(Lab, site_id)
    site.deletion_requested_at = datetime.now(timezone.utc)
    db.commit()
    seat = db.query(User).filter(User.lab_id == site_id).one()
    res = client.post("/api/labs/confirm-deletion", headers=_headers(seat))
    assert res.status_code == 200, res.text
    assert synced[-1] == (lab.id, 0)


# ── The paying lab ───────────────────────────────────────────────────────────


def test_paying_lab_with_sites_cannot_be_deleted(client, db, lab, admin_user, auth_headers, synced):
    from datetime import datetime, timezone

    _add(client, auth_headers)
    lab.deletion_requested_at = datetime.now(timezone.utc)
    db.commit()
    res = client.post("/api/labs/confirm-deletion", headers=auth_headers)
    assert res.status_code == 409
    assert "other sites" in res.json()["detail"]
    db.refresh(lab)
    assert lab.deleted_at is None


def test_super_admin_cannot_delete_a_paying_lab_with_sites(client, db, lab, auth_headers, synced, super_token):
    _add(client, auth_headers)
    lab.billing_status = "cancelled"
    db.commit()
    res = client.delete(f"/api/labs/{lab.id}", headers={"Authorization": f"Bearer {super_token}"})
    assert res.status_code == 409
    db.refresh(lab)
    assert lab.deleted_at is None


def test_sites_follow_the_paying_labs_plan_upgrade(client, db, lab, auth_headers, synced, monkeypatch):
    from app.core.config import settings
    from app.routers import stripe_webhook

    monkeypatch.setattr(settings, "STRIPE_ENTERPRISE_PRICE_ID", "price_enterprise")
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    stripe_webhook._sync_plan_tier(db, lab, {"price_id": "price_enterprise"})
    db.commit()
    assert lab.plan_tier == "enterprise"
    site = db.get(Lab, site_id)
    assert site.plan_tier == "enterprise"
    assert site.settings.get("sso_enabled") is True


def test_site_added_under_enterprise_gets_sso_switched_on(client, db, lab, auth_headers, synced):
    lab.plan_tier = "enterprise"
    db.commit()
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    site = db.get(Lab, site_id)
    assert site.plan_tier == "enterprise"
    assert site.settings.get("sso_enabled") is True


def test_standard_site_does_not_get_sso(client, db, lab, auth_headers, synced):
    site_id = uuid.UUID(_add(client, auth_headers).json()["lab_id"])
    assert not (db.get(Lab, site_id).settings or {}).get("sso_enabled")
