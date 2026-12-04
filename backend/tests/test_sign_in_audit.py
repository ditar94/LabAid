"""Sign-ins, failed sign-ins and lockouts are written to the audit log.

Hospital security reviews ask for a record of who signed in and of failed
attempts. These entries live in the person's home lab, are hidden from the
Audit page's default view, and show when filtered for.
"""

import logging
import uuid

from app.core.security import create_access_token, hash_password
from app.models.models import AuditLog, Lab, User, UserRole


def _login(client, email, password):
    """Sign in through the API with an email and password."""
    return client.post("/api/auth/login", json={"email": email, "password": password})


def _actions(db, user):
    """A user's audit actions, oldest first."""
    return [a.action for a in db.query(AuditLog).filter(AuditLog.user_id == user.id).order_by(AuditLog.created_at)]


def test_successful_sign_in_is_audited(client, db, admin_user):
    assert _login(client, "admin@test.com", "password123").status_code == 200
    entry = db.query(AuditLog).filter(AuditLog.action == "user.login").one()
    assert entry.lab_id == admin_user.lab_id
    assert entry.user_id == admin_user.id
    assert entry.entity_id == admin_user.id


def test_failed_sign_in_is_audited(client, db, admin_user):
    assert _login(client, "admin@test.com", "wrong-password").status_code == 401
    entry = db.query(AuditLog).filter(AuditLog.action == "user.login_failed").one()
    assert entry.lab_id == admin_user.lab_id
    assert entry.note == "Failed attempt 1"
    assert "user.login" not in _actions(db, admin_user)


def test_lockout_is_audited_on_the_fifth_failure(client, db, admin_user):
    for _ in range(4):
        _login(client, "admin@test.com", "wrong-password")
    assert "user.locked_out" not in _actions(db, admin_user)

    _login(client, "admin@test.com", "wrong-password")
    assert _actions(db, admin_user).count("user.login_failed") == 5
    assert _actions(db, admin_user).count("user.locked_out") == 1


def test_unknown_email_is_logged_without_the_address(client, db, caplog):
    with caplog.at_level(logging.WARNING):
        assert _login(client, "nobody@example.com", "whatever123").status_code == 401
    assert db.query(AuditLog).count() == 0
    assert "Failed sign-in" in caplog.text
    assert "nobody@example.com" not in caplog.text


def test_platform_admin_events_go_to_the_app_log(client, db, super_admin, super_token, caplog):
    """A super admin has no lab audit log; audit_log.lab_id must name a lab,
    so writing one there would fail the request (on Postgres)."""
    with caplog.at_level(logging.INFO):
        assert _login(client, "super@test.com", "superpass").status_code == 200
        res = client.post(
            "/api/auth/change-password",
            json={"current_password": "superpass", "new_password": "NewPass1234"},
            headers={"Authorization": f"Bearer {super_token}"},
        )
    assert res.status_code == 200, res.text
    assert db.query(AuditLog).count() == 0
    assert f"user.login for platform admin {super_admin.id}" in caplog.text
    assert "user.password_changed for platform admin" in caplog.text


def test_sign_ins_are_hidden_until_filtered_for(client, db, admin_user, auth_headers):
    _login(client, "admin@test.com", "wrong-password")
    _login(client, "admin@test.com", "password123")

    default = client.get("/api/audit/", headers=auth_headers).json()
    assert not any(row["action"].startswith("user.login") for row in default)

    filtered = client.get("/api/audit/", params={"action": "user.login,user.login_failed"}, headers=auth_headers)
    assert sorted(row["action"] for row in filtered.json()) == ["user.login", "user.login_failed"]


def test_other_labs_cannot_see_sign_ins(client, db, admin_user):
    _login(client, "admin@test.com", "password123")
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    outsider = User(
        id=uuid.uuid4(), lab_id=other.id, email="outsider@test.com", hashed_password=hash_password("x"),
        full_name="Outsider", role=UserRole.LAB_ADMIN, is_active=True,
    )
    db.add(outsider)
    db.commit()
    token = create_access_token({"sub": str(outsider.id), "lab_id": str(other.id), "role": "lab_admin"})

    res = client.get("/api/audit/", params={"action": "user.login"}, headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert res.json() == []
