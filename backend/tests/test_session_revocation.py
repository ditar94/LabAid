"""Sessions end on the server: sign-out, password changes and the 12-hour cap.

Tokens are stateless JWTs, so these tests check that a token copied before
one of these events is refused afterwards, and that the sliding renewal in
``SlidingWindowMiddleware`` can't bring an ended session back.
"""

import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from app.core.security import create_access_token, decode_access_token, hash_password
from app.middleware.auth import COOKIE_NAME, revoke_session
from app.models.models import RevokedSession, User, UserRole


def _claims(user: User) -> dict:
    """The claims a real sign-in puts in a token for ``user``."""
    return {"sub": str(user.id), "lab_id": str(user.lab_id), "role": user.role.value}


def _token(user: User, **overrides) -> str:
    """A valid token for ``user`` with some claims replaced (or removed with None)."""
    payload = decode_access_token(create_access_token(_claims(user)))
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _bearer(token: str) -> dict:
    """An Authorization header for a token, for API clients that don't use the cookie."""
    return {"Authorization": f"Bearer {token}"}


def _older_token(user: User) -> str:
    """A token issued a minute ago, i.e. before any change the test makes now."""
    now = int(time.time())
    return _token(user, iat=now - 60, auth_time=now - 60)


class TestTokenClaims:
    """Tokens carry a session id and sign-in time, renewals keep both, and expiry never runs
    past the session cap.
    """
    def test_tokens_carry_session_claims(self, admin_user):
        payload = decode_access_token(create_access_token(_claims(admin_user)))
        assert payload["sid"] and payload["iat"] and payload["auth_time"]

    def test_renewal_keeps_session_id_and_sign_in_time(self, admin_user):
        first = decode_access_token(create_access_token(_claims(admin_user)))
        renewed = decode_access_token(create_access_token(
            {**_claims(admin_user), "sid": first["sid"], "auth_time": first["auth_time"]}
        ))
        assert renewed["sid"] == first["sid"]
        assert renewed["auth_time"] == first["auth_time"]

    def test_expiry_never_passes_the_session_cap(self, admin_user):
        signed_in = int(time.time()) - (settings.SESSION_MAX_HOURS * 3600 - 600)
        payload = decode_access_token(create_access_token({**_claims(admin_user), "auth_time": signed_in}))
        assert payload["exp"] <= signed_in + settings.SESSION_MAX_HOURS * 3600


class TestSessionChecks:
    """A token with no session id, or from a sign-in older than the cap, is refused; one
    inside the cap works.
    """
    def test_token_without_session_id_is_refused(self, client, admin_user):
        res = client.get("/api/auth/me", headers=_bearer(_token(admin_user, sid=None)))
        assert res.status_code == 401

    def test_session_older_than_cap_is_refused(self, client, admin_user):
        too_old = int(time.time()) - settings.SESSION_MAX_HOURS * 3600 - 60
        res = client.get("/api/auth/me", headers=_bearer(_token(admin_user, auth_time=too_old)))
        assert res.status_code == 401

    def test_session_inside_cap_works(self, client, admin_user):
        earlier = int(time.time()) - 3600
        res = client.get("/api/auth/me", headers=_bearer(_token(admin_user, auth_time=earlier)))
        assert res.status_code == 200


class TestLogout:
    """Signing out revokes only that session (cookie or bearer), succeeds without one, and
    prunes expired revocation rows.
    """
    def test_logout_revokes_the_token(self, client, admin_user):
        login = client.post("/api/auth/login", json={"email": "admin@test.com", "password": "password123"})
        token = login.json()["access_token"]
        assert client.get("/api/auth/me", headers=_bearer(token)).status_code == 200

        assert client.post("/api/auth/logout").status_code == 200

        res = client.get("/api/auth/me", headers=_bearer(token))
        assert res.status_code == 401
        assert "session has ended" in res.json()["detail"]

    def test_logout_with_bearer_token_revokes_it(self, client, admin_user, db):
        token = create_access_token(_claims(admin_user))
        client.post("/api/auth/logout", headers=_bearer(token))
        assert db.get(RevokedSession, decode_access_token(token)["sid"]) is not None
        assert client.get("/api/auth/me", headers=_bearer(token)).status_code == 401

    def test_logout_leaves_other_sessions_signed_in(self, client, admin_user):
        bench, ipad = create_access_token(_claims(admin_user)), create_access_token(_claims(admin_user))
        client.post("/api/auth/logout", headers=_bearer(bench))
        assert client.get("/api/auth/me", headers=_bearer(ipad)).status_code == 200

    def test_logout_without_a_session_still_succeeds(self, client, db):
        assert client.post("/api/auth/logout").status_code == 200
        assert db.query(RevokedSession).count() == 0

    def test_revoking_prunes_expired_rows(self, admin_user, db):
        db.add(RevokedSession(sid="old", expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)))
        db.commit()
        revoke_session(db, decode_access_token(create_access_token(_claims(admin_user))))
        db.commit()
        assert db.get(RevokedSession, "old") is None
        assert db.query(RevokedSession).count() == 1


class TestPasswordEvents:
    """Changing, resetting or setting a password ends the person's other sessions, including
    those on their seats in other labs, but keeps the one that made the change.
    """
    def test_password_change_ends_other_sessions_but_keeps_this_one(self, client, admin_user):
        other_device = _older_token(admin_user)
        this_device = _older_token(admin_user)
        res = client.post(
            "/api/auth/change-password",
            json={"current_password": "password123", "new_password": "NewPass1234"},
            headers=_bearer(this_device),
        )
        assert res.status_code == 200
        assert client.get("/api/auth/me", headers=_bearer(other_device)).status_code == 401
        # The fresh cookie from the change keeps this browser signed in.
        assert client.get("/api/auth/me", cookies={COOKIE_NAME: res.cookies[COOKIE_NAME]}).status_code == 200

    def test_admin_password_reset_signs_the_person_out(self, client, admin_user, auth_headers, lab, db):
        tech = User(
            id=uuid.uuid4(), lab_id=lab.id, email="tech@test.com", hashed_password=hash_password("x"),
            full_name="Tech", role=UserRole.TECH, is_active=True,
        )
        db.add(tech)
        db.commit()
        tech_token = _older_token(tech)
        assert client.get("/api/auth/me", headers=_bearer(tech_token)).status_code == 200

        res = client.post(f"/api/auth/users/{tech.id}/reset-password", headers=auth_headers)
        assert res.status_code == 200
        assert client.get("/api/auth/me", headers=_bearer(tech_token)).status_code == 401

    def test_setting_a_password_from_a_link_signs_out_old_sessions(self, client, invited_user):
        old = _older_token(invited_user)
        res = client.post("/api/auth/accept-invite", json={"token": "valid-test-token-abc123", "password": "NewPass1234"})
        assert res.status_code == 200
        assert client.get("/api/auth/me", headers=_bearer(old)).status_code == 401

    def test_password_change_on_home_row_ends_extra_lab_seat_sessions(self, client, admin_user, db):
        from app.models.models import Lab

        sister = Lab(id=uuid.uuid4(), name="Sister Lab", is_active=True, settings={})
        db.add(sister)
        seat = User(
            id=uuid.uuid4(), lab_id=sister.id, primary_user_id=admin_user.id, email=admin_user.email,
            hashed_password=hash_password("x"), full_name="Test Admin", role=UserRole.TECH, is_active=True,
        )
        db.add(seat)
        db.commit()
        seat_token = _older_token(seat)
        assert client.get("/api/auth/me", headers=_bearer(seat_token)).status_code == 200

        admin_user.sessions_revoked_at = datetime.now(timezone.utc)
        db.commit()
        assert client.get("/api/auth/me", headers=_bearer(seat_token)).status_code == 401


class TestRenewal:
    """The sliding renewal keeps the same session, and never revives a session that was
    signed out or ended by a password change.
    """
    def _half_spent(self, user: User, **overrides) -> str:
        """A cookie token past half its lifetime, so the middleware renews it."""
        exp = int(time.time()) + settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60 // 4
        return _token(user, exp=exp, **overrides)

    def test_live_session_is_renewed_with_the_same_session(self, client, admin_user):
        token = self._half_spent(admin_user)
        res = client.get("/api/auth/me", cookies={COOKIE_NAME: token})
        renewed = decode_access_token(res.cookies[COOKIE_NAME])
        original = decode_access_token(token)
        assert renewed["sid"] == original["sid"]
        assert renewed["auth_time"] == original["auth_time"]
        assert renewed["exp"] > original["exp"]

    def test_signed_out_session_is_not_renewed(self, client, admin_user, db):
        token = self._half_spent(admin_user)
        revoke_session(db, decode_access_token(token))
        db.commit()
        # /api/health needs no login, so only the middleware sees the cookie.
        res = client.get("/api/health", cookies={COOKIE_NAME: token})
        assert COOKIE_NAME not in res.cookies

    def test_session_ended_by_password_change_is_not_renewed(self, client, admin_user, db):
        now = int(time.time())
        token = self._half_spent(admin_user, iat=now - 60, auth_time=now - 60)
        admin_user.sessions_revoked_at = datetime.now(timezone.utc)
        db.commit()
        res = client.get("/api/health", cookies={COOKIE_NAME: token})
        assert COOKIE_NAME not in res.cookies

    def test_logout_response_does_not_hand_back_a_renewed_cookie(self, client, admin_user):
        token = self._half_spent(admin_user)
        res = client.post("/api/auth/logout", cookies={COOKIE_NAME: token})
        assert res.status_code == 200
        assert client.get("/api/auth/me", cookies={COOKIE_NAME: token}).status_code == 401
        session_cookies = [c for c in res.headers.get_list("set-cookie") if c.startswith(f"{COOKIE_NAME}=")]
        assert session_cookies and all("Max-Age=0" in c for c in session_cookies)


class TestSupportAccess:
    """Starting and ending support access in a lab keeps the super admin's original session
    rather than starting a new one.
    """
    def test_starting_and_ending_support_access_stays_in_the_same_session(self, client, super_admin, lab, db):
        lab.settings = {"support_access_enabled": True}
        db.commit()
        signed_in = _older_token(super_admin)
        original = decode_access_token(signed_in)

        started = client.post("/api/auth/impersonate", json={"lab_id": str(lab.id)}, headers=_bearer(signed_in))
        assert started.status_code == 200, started.text
        support = started.json()["token"]
        ended = client.post("/api/auth/end-impersonate", headers=_bearer(support))
        back = ended.json()["token"]

        for token in (support, back):
            claims = decode_access_token(token)
            assert claims["sid"] == original["sid"]
            assert claims["auth_time"] == original["auth_time"]

        client.post("/api/auth/logout", headers=_bearer(back))
        for token in (signed_in, support, back):
            assert client.get("/api/auth/me", headers=_bearer(token)).status_code == 401
