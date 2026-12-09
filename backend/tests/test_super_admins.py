"""Super admins inviting, deactivating and reactivating each other (Super admins screen).

test_role_matrix.py checks that only super admins reach these routes. These tests cover
the rules inside them: invites can't reuse an existing login, the routes never touch a
lab's users, nobody can deactivate themselves, an invite can only be resent while
pending, and every change leaves a platform audit row.
"""

import uuid

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import PlatformAuditLog, User, UserRole

BASE = "/api/admin/super-admins"


@pytest.fixture()
def invites(monkeypatch):
    """Invite emails, captured instead of sent: (address, token) pairs."""
    calls = []
    monkeypatch.setattr(
        "app.routers.super_admins.send_invite_email",
        lambda to, name, token: calls.append((to, token)) or (True, f"https://x/set-password?token={token}"),
    )
    return calls


@pytest.fixture()
def headers(super_token):
    """Bearer headers for the acting super admin."""
    return {"Authorization": f"Bearer {super_token}"}


def _other_super_admin(db, *, active=True, pending=False):
    """Add a second super admin, signed up (or still pending an invite)."""
    user = User(
        id=uuid.uuid4(),
        lab_id=None,
        email=f"{uuid.uuid4().hex[:8]}@staff.io",
        hashed_password=hash_password("password123"),
        full_name="Second Admin",
        role=UserRole.SUPER_ADMIN,
        is_active=active,
        must_change_password=pending,
        invite_token=uuid.uuid4().hex if pending else None,
    )
    db.add(user)
    db.commit()
    return user


def _token_headers(user):
    """Bearer headers for a user, minted directly to skip the rate-limited login."""
    token = create_access_token({"sub": str(user.id), "lab_id": None, "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


def _actions(db, target_id):
    """The platform audit actions recorded against one account, in order."""
    rows = db.query(PlatformAuditLog).filter(PlatformAuditLog.target_user_id == target_id)
    return [r.action for r in rows.order_by(PlatformAuditLog.created_at)]


# ── Inviting ────────────────────────────────────────────────────────────────


def test_invited_super_admin_can_set_a_password_and_use_the_screen(client, db, headers, super_admin, invites):
    res = client.post(BASE, json={"email": "New.Admin@Staff.io", "full_name": "New Admin"}, headers=headers)
    assert res.status_code == 201
    body = res.json()
    assert body["invite_pending"] is True and body["email"] == "new.admin@staff.io"

    user = db.get(User, uuid.UUID(body["id"]))
    assert user.role == UserRole.SUPER_ADMIN and user.lab_id is None
    assert invites == [("new.admin@staff.io", user.invite_token)]
    entry = db.query(PlatformAuditLog).one()
    assert (entry.action, entry.actor_id, entry.target_user_id) == ("super_admin.invited", super_admin.id, user.id)

    accepted = client.post("/api/auth/accept-invite", json={"token": invites[0][1], "password": "BrandNew-Pass1!"})
    assert accepted.status_code == 200
    listing = client.get(BASE, headers={"Authorization": f"Bearer {accepted.json()['access_token']}"})
    assert listing.status_code == 200
    assert {u["email"] for u in listing.json()} == {"super@test.com", "new.admin@staff.io"}


def test_invite_refuses_an_email_that_already_has_a_login(client, db, headers, admin_user, invites):
    res = client.post(BASE, json={"email": admin_user.email.upper(), "full_name": "Lab Admin"}, headers=headers)
    assert res.status_code == 400
    db.refresh(admin_user)
    assert admin_user.role == UserRole.LAB_ADMIN
    assert invites == []
    assert db.query(PlatformAuditLog).count() == 0


def test_list_leaves_out_lab_users(client, headers, admin_user):
    emails = {u["email"] for u in client.get(BASE, headers=headers).json()}
    assert emails == {"super@test.com"}


# ── Deactivating ────────────────────────────────────────────────────────────


def test_deactivated_super_admin_is_signed_out_and_can_be_reactivated(client, db, headers, super_admin):
    other = _other_super_admin(db)
    their_headers = _token_headers(other)
    assert client.get(BASE, headers=their_headers).status_code == 200

    res = client.patch(f"{BASE}/{other.id}", json={"is_active": False}, headers=headers)
    assert res.status_code == 200 and res.json()["is_active"] is False
    assert client.get(BASE, headers=their_headers).status_code == 401

    res = client.patch(f"{BASE}/{other.id}", json={"is_active": True}, headers=headers)
    assert res.status_code == 200 and res.json()["is_active"] is True
    assert _actions(db, other.id) == ["super_admin.deactivated", "super_admin.reactivated"]


def test_super_admin_cannot_deactivate_themselves(client, db, headers, super_admin):
    res = client.patch(f"{BASE}/{super_admin.id}", json={"is_active": False}, headers=headers)
    assert res.status_code == 403
    db.refresh(super_admin)
    assert super_admin.is_active is True
    assert db.query(PlatformAuditLog).count() == 0


def test_screen_cannot_deactivate_a_lab_user(client, db, headers, admin_user):
    res = client.patch(f"{BASE}/{admin_user.id}", json={"is_active": False}, headers=headers)
    assert res.status_code == 404
    db.refresh(admin_user)
    assert admin_user.is_active is True


# ── Resending invites ───────────────────────────────────────────────────────


def test_resend_replaces_a_pending_invite(client, db, headers, invites):
    pending = _other_super_admin(db, pending=True)
    old_token = pending.invite_token
    res = client.post(f"{BASE}/{pending.id}/resend-invite", headers=headers)
    assert res.status_code == 200
    db.refresh(pending)
    assert pending.invite_token != old_token
    assert invites == [(pending.email, pending.invite_token)]
    assert _actions(db, pending.id) == ["super_admin.invite_resent"]


def test_resend_refused_once_a_password_is_set(client, db, headers, invites):
    signed_up = _other_super_admin(db)
    res = client.post(f"{BASE}/{signed_up.id}/resend-invite", headers=headers)
    assert res.status_code == 409
    db.refresh(signed_up)
    assert signed_up.invite_token is None and invites == []


def test_resend_refused_while_deactivated(client, db, headers, invites):
    pending = _other_super_admin(db, active=False, pending=True)
    res = client.post(f"{BASE}/{pending.id}/resend-invite", headers=headers)
    assert res.status_code == 409
    assert invites == []


def test_resend_cannot_reach_a_lab_user(client, db, headers, invited_user, invites):
    res = client.post(f"{BASE}/{invited_user.id}/resend-invite", headers=headers)
    assert res.status_code == 404
    assert invites == []


# ── History ─────────────────────────────────────────────────────────────────


def test_history_names_who_did_what(client, db, headers, invites):
    client.post(BASE, json={"email": "third@staff.io", "full_name": "Third Admin"}, headers=headers)
    rows = client.get(f"{BASE}/history", headers=headers).json()
    assert [(r["action"], r["actor_name"], r["target_name"]) for r in rows] == [
        ("super_admin.invited", "Super Admin", "Third Admin")
    ]
