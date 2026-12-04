"""Renaming a lab: who may do it, uniqueness, demo labs and the audit trail."""

import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import AuditLog, Lab, User, UserRole


def _headers(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({"sub": str(user.id), "lab_id": str(user.lab_id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


def _user(db, lab_id, role):
    """Add an active user with the given role to a lab."""
    user = User(
        id=uuid.uuid4(), lab_id=lab_id, email=f"{uuid.uuid4().hex[:8]}@test.com",
        hashed_password=hash_password("password123"), full_name="Someone",
        role=role, is_active=True, must_change_password=False,
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture()
def other_lab(db):
    """A second lab, whose name must not change and that can't rename this one."""
    lab = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(lab)
    db.commit()
    return lab


def test_lab_admin_renames_their_lab(client, db, lab, admin_user, auth_headers):
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "  Flow Core West  "}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["name"] == "Flow Core West"
    db.refresh(lab)
    assert lab.name == "Flow Core West"


def test_rename_is_audited_with_old_and_new_name(client, db, lab, admin_user, auth_headers):
    old_name = lab.name
    client.patch(f"/api/labs/{lab.id}/name", json={"name": "Flow Core West"}, headers=auth_headers)
    entry = db.query(AuditLog).filter(AuditLog.action == "lab.renamed").one()
    assert entry.lab_id == lab.id
    assert entry.user_id == admin_user.id
    assert old_name in entry.before_state
    assert "Flow Core West" in entry.after_state


def test_lab_admin_cannot_rename_another_lab(client, db, other_lab, auth_headers):
    res = client.patch(f"/api/labs/{other_lab.id}/name", json={"name": "Hijacked"}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(other_lab)
    assert other_lab.name == "Other Lab"
    assert db.query(AuditLog).filter(AuditLog.action == "lab.renamed").count() == 0


@pytest.mark.parametrize("role", [UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY])
def test_only_admins_can_rename(client, db, lab, role):
    user = _user(db, lab.id, role)
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "Renamed"}, headers=_headers(user))
    assert res.status_code == 403
    db.refresh(lab)
    assert lab.name != "Renamed"


def test_super_admin_can_rename_any_lab(client, db, other_lab, super_admin, super_token):
    res = client.patch(
        f"/api/labs/{other_lab.id}/name", json={"name": "Renamed By Support"},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 200, res.text
    db.refresh(other_lab)
    assert other_lab.name == "Renamed By Support"


def test_name_taken_by_another_lab_is_refused_regardless_of_case(client, db, lab, other_lab, auth_headers):
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "OTHER LAB"}, headers=auth_headers)
    assert res.status_code == 409
    db.refresh(lab)
    assert lab.name != "OTHER LAB"


def test_changing_only_the_case_of_own_name_is_allowed(client, db, lab, auth_headers):
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": lab.name.upper()}, headers=auth_headers)
    assert res.status_code == 200, res.text


def test_blank_name_is_refused(client, db, lab, auth_headers):
    old_name = lab.name
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "   "}, headers=auth_headers)
    assert res.status_code == 400
    db.refresh(lab)
    assert lab.name == old_name


def test_demo_lab_cannot_be_renamed(client, db, lab, auth_headers):
    lab.is_demo = True
    db.commit()
    old_name = lab.name
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "My Demo"}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(lab)
    assert lab.name == old_name


# ── Stripe customer name ─────────────────────────────────────────────────────


class _FakeCustomers:
    """Stands in for Stripe's customers API: reports a customer name and records updates, or
    fails like an outage.
    """
    def __init__(self, name, fail=False):
        self.name, self.fail, self.updates = name, fail, []

    def retrieve(self, customer_id):
        """The customer with the configured name, or an error when Stripe is set to be down."""
        if self.fail:
            raise RuntimeError("Stripe is down")
        return type("Customer", (), {"name": self.name})()

    def update(self, customer_id, params):
        """Record the update instead of sending it."""
        self.updates.append((customer_id, params))


@pytest.fixture()
def stripe_customers(monkeypatch, db, lab):
    """A lab with a Stripe customer, and a fake client that records updates."""
    from app.core.config import settings
    from app.services import stripe_service

    lab.stripe_customer_id = "cus_test"
    db.commit()
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_dummy")

    def install(name, fail=False):
        customers = _FakeCustomers(name, fail)
        monkeypatch.setattr(stripe_service, "get_stripe_client", lambda: type("C", (), {"customers": customers})())
        return customers

    return install


def test_rename_updates_stripe_customer_still_named_after_the_lab(client, lab, auth_headers, stripe_customers):
    customers = stripe_customers(lab.name)
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "Flow Core West"}, headers=auth_headers)
    assert res.status_code == 200
    assert customers.updates == [("cus_test", {"metadata": {"lab_name": "Flow Core West"}, "name": "Flow Core West"})]


def test_rename_keeps_a_business_name_the_lab_entered(client, lab, auth_headers, stripe_customers):
    customers = stripe_customers("Riverside University Purchasing")
    client.patch(f"/api/labs/{lab.id}/name", json={"name": "Flow Core West"}, headers=auth_headers)
    assert customers.updates == [("cus_test", {"metadata": {"lab_name": "Flow Core West"}})]


def test_rename_succeeds_when_stripe_fails(client, db, lab, auth_headers, stripe_customers):
    stripe_customers(lab.name, fail=True)
    res = client.patch(f"/api/labs/{lab.id}/name", json={"name": "Flow Core West"}, headers=auth_headers)
    assert res.status_code == 200
    db.refresh(lab)
    assert lab.name == "Flow Core West"
