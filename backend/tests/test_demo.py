"""Tests for the self-serve demo: magic links, demo sessions and their limits."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.core.security import hash_password, verify_password
from app.models.models import DemoLead, Lab, User, UserRole


@pytest.fixture()
def demo_lab(db):
    """An available demo lab with its (inactive) demo user."""
    lab = Lab(id=uuid.uuid4(), name="Demo Lab 1", is_active=True, is_demo=True,
              demo_status="available", settings={})
    db.add(lab)
    db.flush()
    db.add(User(
        id=uuid.uuid4(), lab_id=lab.id, email="demo-1@demo.labaid.io",
        hashed_password=hash_password("unknown-to-visitors"), full_name="Demo User",
        role=UserRole.LAB_ADMIN, is_active=False,
    ))
    db.commit()
    return lab


def _demo_user(db, lab):
    """The demo lab's one user."""
    return db.query(User).filter(User.lab_id == lab.id).one()


def _try_demo(client, email, send_email):
    """Request a demo for `email` with demo emails on or off; return the response body and the email mock."""
    with patch("app.routers.demo.settings.DEMO_SEND_EMAIL", send_email), \
            patch("app.routers.demo.send_demo_ready_email") as send:
        res = client.post("/api/demo/try", json={"email": email})
    assert res.status_code == 200
    return res.json(), send


class TestTryDemo:
    """Requesting a demo never returns an emailed sign-in link in the response; only when
    demo emails are off is the link returned instead.
    """
    def test_emailed_link_is_not_returned(self, client, db, demo_lab):
        """When the link is emailed, the response must not hand it to whoever typed the address."""
        body, send = _try_demo(client, "visitor@lab.org", send_email=True)

        assert body["status"] == "assigned"
        assert body["auto_login"] is False
        assert body["login_link"] is None
        send.assert_called_once()
        assert _demo_user(db, demo_lab).invite_token in send.call_args.args[1]

    def test_reentry_link_is_not_returned(self, client, db, demo_lab):
        _try_demo(client, "visitor@lab.org", send_email=True)

        body, send = _try_demo(client, "visitor@lab.org", send_email=True)

        assert body["status"] == "assigned"
        assert body["login_link"] is None
        send.assert_called_once()

    def test_link_returned_when_email_is_off(self, client, db, demo_lab):
        body, send = _try_demo(client, "visitor@lab.org", send_email=False)

        assert body["auto_login"] is True
        assert _demo_user(db, demo_lab).invite_token in body["login_link"]
        send.assert_not_called()


class TestDemoSession:
    """Demo sign-in links work once, can't be used to set a password, and the session ends
    when the demo lab is reset or expires.
    """
    def _log_in(self, client, db, demo_lab):
        """Request a demo and follow its sign-in link; return the token used."""
        _try_demo(client, "visitor@lab.org", send_email=False)
        token = _demo_user(db, demo_lab).invite_token
        res = client.get(f"/api/demo/login?token={token}", follow_redirects=False)
        assert res.status_code == 302
        return token

    def test_magic_link_is_single_use(self, client, db, demo_lab):
        token = self._log_in(client, db, demo_lab)

        res = client.get(f"/api/demo/login?token={token}", follow_redirects=False)

        assert res.status_code == 400

    def test_session_ends_when_lab_is_reset(self, client, db, demo_lab):
        """A visitor's session must not carry over to the next visitor's use of the same lab."""
        self._log_in(client, db, demo_lab)
        assert client.get("/api/auth/me").status_code == 200

        # The demo runs out, the hourly job resets the lab, and the next
        # visitor takes it and logs in (reactivating the shared demo user).
        demo_lab.demo_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"), \
                patch("app.routers.demo.wipe_demo_lab"), patch("app.routers.demo.seed_demo_lab"):
            res = client.post("/api/internal/demo-expire", headers={"Authorization": "Bearer cron-secret"})
        assert res.json()["expired"] == 1
        _try_demo(client, "next@lab.org", send_email=True)
        _demo_user(db, demo_lab).is_active = True
        db.commit()

        assert client.get("/api/auth/me").status_code == 403

    def test_session_ends_when_demo_expires(self, client, db, demo_lab):
        self._log_in(client, db, demo_lab)

        demo_lab.demo_expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()

        assert client.get("/api/auth/me").status_code == 403

    def test_magic_link_cannot_set_a_password(self, client, db, demo_lab):
        """An active demo user's magic link must not work as an invite to set a password."""
        self._log_in(client, db, demo_lab)
        _try_demo(client, "visitor@lab.org", send_email=False)  # re-entry issues a new link
        user = _demo_user(db, demo_lab)
        assert user.is_active is True

        res = client.post("/api/auth/accept-invite",
                          json={"token": user.invite_token, "password": "NewPassword123!"})

        assert res.status_code == 403
        db.refresh(user)
        assert verify_password("unknown-to-visitors", user.hashed_password)


class TestScheduledDemoExpiry:
    """The hourly Render cron calls /api/internal/demo-expire."""

    def _call(self, client, token):
        """Call the demo-expiry cron endpoint with the given secret, with lab reseeding and
        emails mocked; return the response and the email mock.
        """
        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"), \
                patch("app.routers.demo.wipe_demo_lab"), patch("app.routers.demo.seed_demo_lab"), \
                patch("app.routers.demo.send_demo_ready_email") as send, \
                patch("app.routers.demo.settings.DEMO_SEND_EMAIL", True):
            res = client.post("/api/internal/demo-expire", headers={"Authorization": f"Bearer {token}"})
        return res, send

    def test_requires_cron_secret(self, client, db, demo_lab):
        res, _ = self._call(client, "wrong")
        assert res.status_code == 401

    def test_expired_demo_goes_to_next_waitlisted_visitor(self, client, db, demo_lab):
        demo_lab.demo_status = "in_use"
        demo_lab.demo_assigned_email = "first@lab.org"
        demo_lab.demo_assigned_at = datetime.now(timezone.utc) - timedelta(hours=73)
        demo_lab.demo_expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db.add(DemoLead(email="waiting@lab.org", status="waitlisted"))
        db.commit()

        res, send = self._call(client, "cron-secret")

        assert res.status_code == 200
        assert res.json()["expired"] == 1
        db.refresh(demo_lab)
        assert demo_lab.demo_assigned_email == "waiting@lab.org"
        assert demo_lab.demo_cycle_count == 1
        assert send.call_args.args[0] == "waiting@lab.org"

    def _start_demo(self, db, lab, minutes_ago, clicked):
        """Hand the demo lab to a visitor `minutes_ago`, who has or hasn't clicked the sign-in link yet."""
        lab.demo_status = "in_use"
        lab.demo_assigned_email = "visitor@lab.org"
        lab.demo_assigned_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        lab.demo_expires_at = datetime.now(timezone.utc) + timedelta(hours=48)
        user = _demo_user(db, lab)
        user.invite_token = "pending-link"
        user.is_active = clicked
        db.commit()

    def test_unclicked_reservation_is_released(self, client, db, demo_lab):
        self._start_demo(db, demo_lab, minutes_ago=30, clicked=False)

        res, _ = self._call(client, "cron-secret")

        assert res.json()["released"] == 1
        db.refresh(demo_lab)
        assert demo_lab.demo_status == "available"

    def test_active_demo_with_pending_reentry_link_is_kept(self, client, db, demo_lab):
        """A re-entry link leaves a token on an active visitor; that must not free their lab."""
        self._start_demo(db, demo_lab, minutes_ago=30, clicked=True)

        res, _ = self._call(client, "cron-secret")

        assert res.json()["released"] == 0
        db.refresh(demo_lab)
        assert demo_lab.demo_status == "in_use"
        assert demo_lab.demo_assigned_email == "visitor@lab.org"


class TestDemoPoolStaysAvailable:
    """Prospects get a demo lab instead of the waitlist, and smoke tests don't hold slots."""

    def _request(self, client, email, source="landing_page"):
        """Request a demo with lab seeding mocked, from the given source (landing page or smoke test); return the response body and the seeding mock."""
        with patch("app.routers.demo.settings.DEMO_SEND_EMAIL", False), \
                patch("app.routers.demo.seed_demo_lab") as seed, \
                patch("app.routers.demo.wipe_demo_lab"):
            res = client.post("/api/demo/try", json={"email": email, "source": source})
        assert res.status_code == 200
        return res.json(), seed

    def _demo_labs(self, db):
        """Every demo lab in the pool."""
        return db.query(Lab).filter(Lab.is_demo.is_(True)).all()

    def test_prospect_gets_a_new_lab_when_all_are_in_use(self, client, db, demo_lab):
        self._request(client, "first@lab.org")

        body, seed = self._request(client, "second@lab.org")

        assert body["status"] == "assigned"
        labs = self._demo_labs(db)
        assert len(labs) == 2
        new_lab = next(lab for lab in labs if lab.id != demo_lab.id)
        assert new_lab.demo_assigned_email == "second@lab.org"
        assert db.query(User).filter(User.lab_id == new_lab.id).one().email == "demo-2@demo.labaid.io"
        seed.assert_called_once()

    def test_prospect_is_waitlisted_once_the_pool_is_full(self, client, db, demo_lab):
        self._request(client, "first@lab.org")

        with patch("app.routers.demo.settings.DEMO_POOL_MAX", 1):
            body, seed = self._request(client, "second@lab.org")

        assert body["status"] == "waitlisted"
        assert len(self._demo_labs(db)) == 1
        seed.assert_not_called()
        assert db.query(DemoLead).filter(DemoLead.email == "second@lab.org").one().status == "waitlisted"

    def test_smoke_test_neither_grows_the_pool_nor_joins_the_waitlist(self, client, db, demo_lab):
        self._request(client, "first@lab.org")

        body, seed = self._request(client, "smoke+demo@example.com", source="smoke_test")

        assert body["status"] == "waitlisted"
        assert len(self._demo_labs(db)) == 1
        seed.assert_not_called()
        assert db.query(DemoLead).filter(DemoLead.email == "smoke+demo@example.com").count() == 0

    def _assign_to_smoke_test(self, client, db, demo_lab, minutes_ago):
        """Give the demo lab to a smoke test run `minutes_ago` that has signed in."""
        self._request(client, "smoke+demo@example.com", source="smoke_test")
        demo_lab.demo_assigned_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        _demo_user(db, demo_lab).is_active = True  # the test logged in
        db.commit()

    def test_smoke_test_lab_is_reset_after_a_few_minutes(self, client, db, demo_lab):
        self._assign_to_smoke_test(client, db, demo_lab, minutes_ago=20)

        body, _ = self._request(client, "prospect@lab.org")

        assert body["status"] == "assigned"
        db.refresh(demo_lab)
        assert demo_lab.demo_assigned_email == "prospect@lab.org"
        assert demo_lab.demo_cycle_count == 1
        assert len(self._demo_labs(db)) == 1

    def test_fresh_smoke_test_lab_is_kept(self, client, db, demo_lab):
        self._assign_to_smoke_test(client, db, demo_lab, minutes_ago=5)

        self._request(client, "prospect@lab.org")

        db.refresh(demo_lab)
        assert demo_lab.demo_assigned_email == "smoke+demo@example.com"

    def test_freed_lab_skips_waitlisted_smoke_tests(self, client, db, demo_lab):
        demo_lab.demo_status = "expired"
        db.add(DemoLead(email="smoke+old@example.com", status="waitlisted", source="smoke_test",
                        created_at=datetime.now(timezone.utc) - timedelta(days=1)))
        db.add(DemoLead(email="waiting@lab.org", status="waitlisted", source="landing_page"))
        db.commit()

        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"), \
                patch("app.routers.demo.wipe_demo_lab"), patch("app.routers.demo.seed_demo_lab"), \
                patch("app.routers.demo.send_demo_ready_email"), \
                patch("app.routers.demo.settings.DEMO_SEND_EMAIL", True):
            client.post("/api/internal/demo-expire", headers={"Authorization": "Bearer cron-secret"})

        db.refresh(demo_lab)
        assert demo_lab.demo_assigned_email == "waiting@lab.org"

    def test_new_lab_number_follows_the_highest_existing_one(self, client, db, demo_lab):
        """A deleted demo lab leaves its user behind; counting labs would reuse its email."""
        db.add(User(id=uuid.uuid4(), email="demo-7@demo.labaid.io", hashed_password="x",
                    full_name="Demo User", role=UserRole.LAB_ADMIN, is_active=False))
        db.commit()
        self._request(client, "first@lab.org")

        body, _ = self._request(client, "second@lab.org")

        assert body["status"] == "assigned"
        new_lab = db.query(Lab).filter(Lab.demo_assigned_email == "second@lab.org").one()
        assert new_lab.name == "Demo Lab 8"
        assert db.query(User).filter(User.lab_id == new_lab.id).one().email == "demo-8@demo.labaid.io"

    def test_number_taken_at_the_same_moment_is_retried(self, client, db, demo_lab):
        self._request(client, "first@lab.org")

        # The first pick collides with demo lab 1, as a concurrent request would
        with patch("app.routers.demo._next_demo_number", side_effect=[1, 2]):
            body, _ = self._request(client, "second@lab.org")

        assert body["status"] == "assigned"
        new_lab = db.query(Lab).filter(Lab.demo_assigned_email == "second@lab.org").one()
        assert db.query(User).filter(User.lab_id == new_lab.id).one().email == "demo-2@demo.labaid.io"
        assert len(self._demo_labs(db)) == 2
