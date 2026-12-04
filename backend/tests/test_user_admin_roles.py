"""Role rules enforced inside handlers rather than by ``require_role``.

test_role_matrix.py pins which roles reach each endpoint. These tests cover
the checks the handlers make after that: who a lab admin may promote, demote
or deactivate (a fellow admin, with a notice email, but never the lab's last
active admin), that a role change or deactivation takes effect on tokens
already issued, and the super-admin-only lab endpoints that check the role
inline.
"""

import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import Antibody, AuditLog, Lab, Lot, Organization, User, UserRole


def _user(db, lab_id, role, email=None):
    """Add an active user with the given role to a lab."""
    user = User(
        id=uuid.uuid4(),
        lab_id=lab_id,
        email=email or f"{uuid.uuid4().hex[:8]}@roles.io",
        hashed_password=hash_password("password123"),
        full_name=role.value,
        role=role,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    return user


def _headers(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({"sub": str(user.id), "lab_id": str(user.lab_id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def other_lab(db):
    """A second lab, whose users this lab's admins must not manage."""
    lab = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(lab)
    db.commit()
    return lab


# ── Role changes ────────────────────────────────────────────────────────────


def test_lab_admin_can_promote_a_tech(client, db, lab, auth_headers, admin_user):
    tech = _user(db, lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{tech.id}/role", json={"role": "supervisor"}, headers=auth_headers)
    assert res.status_code == 200
    db.refresh(tech)
    assert tech.role == UserRole.SUPERVISOR
    entry = db.query(AuditLog).filter(AuditLog.action == "user.role_changed").one()
    assert entry.entity_id == tech.id and entry.user_id == admin_user.id


@pytest.fixture()
def sent(monkeypatch):
    """Admin-access notices, captured instead of sent."""
    calls = []
    monkeypatch.setattr(
        "app.routers.auth.send_admin_access_changed_email",
        lambda to, name, actor, change: calls.append((to, change)) or True,
    )
    return calls


def test_lab_admin_can_demote_a_fellow_admin(client, db, lab, auth_headers, admin_user, sent):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN, email="peer@roles.io")
    res = client.patch(f"/api/auth/users/{peer.id}/role", json={"role": "tech"}, headers=auth_headers)
    assert res.status_code == 200
    db.refresh(peer)
    assert peer.role == UserRole.TECH
    entry = db.query(AuditLog).filter(AuditLog.action == "user.role_changed").one()
    assert entry.entity_id == peer.id and entry.user_id == admin_user.id
    assert sent == [("peer@roles.io", "changed your role to Tech")]


def test_promoting_to_admin_sends_no_notice(client, db, lab, auth_headers, sent):
    tech = _user(db, lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{tech.id}/role", json={"role": "lab_admin"}, headers=auth_headers)
    assert res.status_code == 200
    assert sent == []


def test_last_active_admin_cannot_be_demoted(client, db, lab, admin_user, super_token, sent):
    res = client.patch(
        f"/api/auth/users/{admin_user.id}/role", json={"role": "supervisor"},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 400
    assert res.json()["detail"] == "A lab needs at least one active lab admin"
    db.refresh(admin_user)
    assert admin_user.role == UserRole.LAB_ADMIN
    assert sent == []


def test_inactive_admins_do_not_count_as_the_remaining_admin(client, db, lab, admin_user, super_token):
    former = _user(db, lab.id, UserRole.LAB_ADMIN)
    former.is_active = False
    db.commit()
    res = client.patch(
        f"/api/auth/users/{admin_user.id}", json={"is_active": False},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 400
    db.refresh(admin_user)
    assert admin_user.is_active


def test_super_admin_can_demote_a_lab_admin(client, db, lab, admin_user, super_token):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN)
    res = client.patch(
        f"/api/auth/users/{peer.id}/role", json={"role": "supervisor"},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 200
    db.refresh(peer)
    assert peer.role == UserRole.SUPERVISOR


def test_lab_admin_cannot_change_own_role(client, db, auth_headers, admin_user):
    res = client.patch(f"/api/auth/users/{admin_user.id}/role", json={"role": "tech"}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(admin_user)
    assert admin_user.role == UserRole.LAB_ADMIN


def test_lab_admin_cannot_make_a_super_admin(client, db, lab, auth_headers):
    tech = _user(db, lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{tech.id}/role", json={"role": "super_admin"}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(tech)
    assert tech.role == UserRole.TECH


def test_lab_admin_cannot_change_role_in_another_lab(client, db, other_lab, auth_headers):
    outsider = _user(db, other_lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{outsider.id}/role", json={"role": "lab_admin"}, headers=auth_headers)
    assert res.status_code == 404
    db.refresh(outsider)
    assert outsider.role == UserRole.TECH


# ── Edits, deactivation and password resets ─────────────────────────────────


def test_lab_admin_can_deactivate_a_fellow_admin(client, db, lab, auth_headers, admin_user, sent):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN, email="peer@roles.io")
    res = client.patch(f"/api/auth/users/{peer.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 200
    db.refresh(peer)
    assert not peer.is_active
    entry = db.query(AuditLog).filter(AuditLog.action == "user.updated").one()
    assert entry.entity_id == peer.id and entry.user_id == admin_user.id
    assert sent == [("peer@roles.io", "deactivated your account")]


def test_deactivating_a_tech_sends_no_admin_notice(client, db, lab, auth_headers, sent):
    tech = _user(db, lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{tech.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 200
    assert sent == []


def test_last_active_admin_cannot_be_deactivated(client, db, lab, admin_user, super_token, sent):
    res = client.patch(
        f"/api/auth/users/{admin_user.id}", json={"is_active": False},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 400
    db.refresh(admin_user)
    assert admin_user.is_active
    assert sent == []


def test_lab_admin_cannot_deactivate_themselves(client, db, auth_headers, admin_user):
    _user(db, admin_user.lab_id, UserRole.LAB_ADMIN)
    res = client.patch(f"/api/auth/users/{admin_user.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(admin_user)
    assert admin_user.is_active


def test_lab_admin_cannot_change_a_fellow_admins_email(client, db, lab, auth_headers):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN, email="peer@roles.io")
    res = client.patch(f"/api/auth/users/{peer.id}", json={"email": "mine@roles.io"}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(peer)
    assert peer.email == "peer@roles.io"


def test_lab_admin_cannot_reset_a_fellow_admins_password(client, db, lab, auth_headers):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN)
    res = client.post(f"/api/auth/users/{peer.id}/reset-password", headers=auth_headers)
    assert res.status_code == 403
    db.refresh(peer)
    assert peer.invite_token is None
    assert not peer.must_change_password


def test_lab_admin_can_reset_a_techs_password(client, db, lab, auth_headers):
    tech = _user(db, lab.id, UserRole.TECH)
    res = client.post(f"/api/auth/users/{tech.id}/reset-password", headers=auth_headers)
    assert res.status_code == 200
    db.refresh(tech)
    assert tech.invite_token is not None


def test_lab_admin_cannot_edit_user_in_another_lab(client, db, other_lab, auth_headers):
    outsider = _user(db, other_lab.id, UserRole.TECH)
    res = client.patch(f"/api/auth/users/{outsider.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 404
    db.refresh(outsider)
    assert outsider.is_active


def test_lab_admin_cannot_reset_password_in_another_lab(client, db, other_lab, auth_headers):
    outsider = _user(db, other_lab.id, UserRole.TECH)
    res = client.post(f"/api/auth/users/{outsider.id}/reset-password", headers=auth_headers)
    assert res.status_code == 404
    db.refresh(outsider)
    assert outsider.invite_token is None


def test_lab_admin_cannot_create_user_with_higher_role(client, auth_headers):
    res = client.post(
        "/api/auth/users",
        json={"email": "boss@roles.io", "full_name": "Boss", "role": "super_admin"},
        headers=auth_headers,
    )
    assert res.status_code == 403


def test_users_list_shows_own_lab_only(client, db, lab, other_lab):
    supervisor = _user(db, lab.id, UserRole.SUPERVISOR)
    _user(db, other_lab.id, UserRole.TECH, email="outsider@roles.io")
    res = client.get("/api/auth/users", headers=_headers(supervisor))
    assert res.status_code == 200
    assert "outsider@roles.io" not in {u["email"] for u in res.json()}


# ── Changes reach tokens already issued ─────────────────────────────────────


@pytest.fixture()
def pending_lot(db, lab):
    """A lot awaiting QC, for checking that a demoted user loses the right to approve it at once."""
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="FITC")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="L-1")
    db.add_all([antibody, lot])
    db.commit()
    return lot


def test_demotion_applies_to_an_existing_session(client, db, lab, auth_headers, pending_lot):
    """The role is read from the database on every request, not from the token."""
    supervisor = _user(db, lab.id, UserRole.SUPERVISOR)
    headers = _headers(supervisor)
    res = client.patch(f"/api/auth/users/{supervisor.id}/role", json={"role": "tech"}, headers=auth_headers)
    assert res.status_code == 200

    res = client.patch(f"/api/lots/{pending_lot.id}/qc", json={"qc_status": "approved"}, headers=headers)
    assert res.status_code == 403
    db.refresh(pending_lot)
    assert pending_lot.qc_status.value == "pending"


def test_deactivation_ends_an_existing_session(client, db, lab, auth_headers):
    tech = _user(db, lab.id, UserRole.TECH)
    headers = _headers(tech)
    assert client.get("/api/auth/me", headers=headers).status_code == 200
    res = client.patch(f"/api/auth/users/{tech.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401


# ── Lab endpoints that check for super admin inline ─────────────────────────


@pytest.mark.parametrize("role", [UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY])
def test_only_super_admin_lists_labs(client, db, lab, role):
    res = client.get("/api/labs/", headers=_headers(_user(db, lab.id, role)))
    assert res.status_code == 403


@pytest.mark.parametrize("role", [UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY])
def test_only_super_admin_creates_labs(client, db, lab, role):
    before = db.query(Lab).count()
    res = client.post("/api/labs/", json={"name": "Side Lab"}, headers=_headers(_user(db, lab.id, role)))
    assert res.status_code == 403
    assert db.query(Lab).count() == before


def test_super_admin_lists_labs(client, lab, super_token):
    res = client.get("/api/labs/", headers={"Authorization": f"Bearer {super_token}"})
    assert res.status_code == 200
    assert str(lab.id) in {item["id"] for item in res.json()}


def test_lab_admin_cannot_change_another_labs_settings(client, db, other_lab, auth_headers):
    res = client.patch(f"/api/labs/{other_lab.id}/settings", json={"storage_enabled": True}, headers=auth_headers)
    assert res.status_code == 403
    db.refresh(other_lab)
    assert not (other_lab.settings or {}).get("storage_enabled")


def test_admin_notice_escapes_names():
    from app.services.email import _admin_access_changed_html

    html = _admin_access_changed_html("<b>Pat</b>", "Sam & Co", "deactivated your account")
    assert "<b>Pat</b>" not in html and "&lt;b&gt;Pat&lt;/b&gt;" in html
    assert "Sam &amp; Co" in html


# ── Seats in sister labs (multi-site) ──────────────────────────────────────


@pytest.fixture()
def sister_lab(db, lab):
    """A sister lab in the same organization as the test lab."""
    organization = Organization(id=uuid.uuid4(), name="Network")
    sister = Lab(id=uuid.uuid4(), name="Sister Lab", is_active=True, settings={}, organization_id=organization.id)
    lab.organization_id = organization.id
    db.add_all([organization, sister])
    db.commit()
    return sister


def _seat(db, home, lab_id, role):
    """``home``'s extra row in another lab, sharing their login."""
    seat = User(
        id=uuid.uuid4(), lab_id=lab_id, email=home.email, hashed_password=home.hashed_password,
        full_name=home.full_name, role=role, is_active=True, must_change_password=False,
        primary_user_id=home.id,
    )
    db.add(seat)
    db.commit()
    return seat


def test_seat_with_deactivated_home_does_not_count_as_remaining_admin(
    client, db, lab, sister_lab, admin_user, super_token,
):
    """The other admin is a seat whose home login is off, so it can't sign in."""
    outsider_home = _user(db, lab.id, UserRole.TECH)
    _seat(db, outsider_home, sister_lab.id, UserRole.LAB_ADMIN)
    outsider_home.is_active = False
    sister_admin = _user(db, sister_lab.id, UserRole.LAB_ADMIN)
    db.commit()

    res = client.patch(
        f"/api/auth/users/{sister_admin.id}", json={"is_active": False},
        headers={"Authorization": f"Bearer {super_token}"},
    )
    assert res.status_code == 400
    db.refresh(sister_admin)
    assert sister_admin.is_active


def test_deactivating_a_home_login_keeps_sister_labs_an_admin(client, db, lab, sister_lab, auth_headers):
    """Deactivating someone's home row switches off their seats too."""
    peer = _user(db, lab.id, UserRole.LAB_ADMIN)
    _seat(db, peer, sister_lab.id, UserRole.LAB_ADMIN)  # the sister lab's only admin

    res = client.patch(f"/api/auth/users/{peer.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 400
    db.refresh(peer)
    assert peer.is_active


def test_deactivating_a_home_login_is_fine_when_sister_lab_has_another_admin(
    client, db, lab, sister_lab, auth_headers,
):
    peer = _user(db, lab.id, UserRole.LAB_ADMIN)
    _seat(db, peer, sister_lab.id, UserRole.LAB_ADMIN)
    _user(db, sister_lab.id, UserRole.LAB_ADMIN)

    res = client.patch(f"/api/auth/users/{peer.id}", json={"is_active": False}, headers=auth_headers)
    assert res.status_code == 200
