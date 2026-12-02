"""Daily alert digest: lots expiring soon and lots waiting for QC, emailed once to supervisors and admins."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.models.models import Antibody, Lab, Lot, QCStatus, UserRole, Vial, VialStatus
from app.routers import internal
from app.services.alert_digest_service import build_alert_digests
from tests.test_orders import _headers, _make_user

TODAY = date(2026, 12, 2)


@pytest.fixture()
def supervisor(db, lab):
    return _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")


@pytest.fixture()
def tech(db, lab):
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


def _lot(db, lab, *, expires_in=10, qc=QCStatus.APPROVED, vials=2, vial_status=VialStatus.SEALED,
         archived=False, lot_number="L-1", target="CD3", vial_lab=None):
    """An antibody with one lot expiring `expires_in` days after TODAY and `vials` vials."""
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target=target, fluorochrome="PE")
    lot = Lot(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number=lot_number, qc_status=qc,
        expiration_date=TODAY + timedelta(days=expires_in), is_archived=archived,
    )
    db.add_all([ab, lot])
    db.flush()
    for _ in range(vials):
        db.add(Vial(id=uuid.uuid4(), lab_id=(vial_lab or lab).id, lot_id=lot.id, status=vial_status))
    db.commit()
    return lot


def _digest(db):
    emails = build_alert_digests(db, today=TODAY)
    db.commit()
    return emails


def _by_recipient(emails):
    return {e.to: e for e in emails}


class TestExpiring:
    def test_lot_in_window_emailed_once_to_supervisors_and_admins(self, db, lab, admin_user, supervisor, tech):
        lot = _lot(db, lab, expires_in=10)

        emails = _by_recipient(_digest(db))
        assert set(emails) == {"admin@test.com", "sup@test.com"}
        email = emails["sup@test.com"]
        assert email.subject == "LabAid: 1 lot expiring soon"
        assert "CD3-PE lot L-1 expires in 10 days (2026-12-12), 2 vials on hand" in email.html
        assert lot.expiry_alert_sent_at is not None

        assert _digest(db) == []

    def test_lot_outside_default_window_not_listed(self, db, lab, admin_user):
        _lot(db, lab, expires_in=31)
        assert _digest(db) == []

    def test_lab_window_setting_is_used(self, db, lab, admin_user):
        lab.settings = {"expiry_warn_days": 60}
        db.commit()
        _lot(db, lab, expires_in=45)
        assert len(_digest(db)) == 1

    def test_expired_lot_not_listed(self, db, lab, admin_user):
        _lot(db, lab, expires_in=-1)
        assert _digest(db) == []

    @pytest.mark.parametrize("kwargs", [
        {"vials": 0},
        {"vial_status": VialStatus.DEPLETED},
        {"archived": True},
        {"qc": QCStatus.FAILED},
    ])
    def test_lots_nobody_can_use_are_skipped(self, db, lab, admin_user, kwargs):
        _lot(db, lab, expires_in=5, **kwargs)
        assert _digest(db) == []

    def test_opened_vials_count_as_on_hand(self, db, lab, admin_user):
        _lot(db, lab, expires_in=0, vials=1, vial_status=VialStatus.OPENED)
        [email] = _digest(db)
        assert "expires today (2026-12-02), 1 vial on hand" in email.html

    def test_changing_expiry_reports_the_lot_again(self, client, db, lab, admin_user, supervisor):
        lot = _lot(db, lab, expires_in=10)
        _digest(db)

        res = client.patch(
            f"/api/lots/{lot.id}",
            json={"expiration_date": (TODAY + timedelta(days=3)).isoformat(), "reason": "Label misread"},
            headers=_headers(supervisor),
        )
        assert res.status_code == 200, res.text
        db.refresh(lot)
        assert lot.expiry_alert_sent_at is None
        assert len(_digest(db)) == 2


class TestWaitingForQC:
    def test_pending_lot_emailed_once(self, db, lab, admin_user, supervisor, tech):
        lot = _lot(db, lab, expires_in=200, qc=QCStatus.PENDING)

        emails = _by_recipient(_digest(db))
        assert set(emails) == {"admin@test.com", "sup@test.com"}
        assert emails["sup@test.com"].subject == "LabAid: 1 lot waiting for QC"
        assert "Waiting for QC" in emails["sup@test.com"].html
        assert "CD3-PE lot L-1" in emails["sup@test.com"].html
        assert lot.qc_alert_sent_at is not None

        assert _digest(db) == []

    def test_archived_pending_lot_not_listed(self, db, lab, admin_user):
        _lot(db, lab, expires_in=200, qc=QCStatus.PENDING, archived=True)
        assert _digest(db) == []

    def test_expiring_and_pending_share_one_email(self, db, lab, admin_user):
        _lot(db, lab, expires_in=5, qc=QCStatus.PENDING)
        [email] = _digest(db)
        assert email.subject == "LabAid: 1 lot expiring soon, 1 lot waiting for QC"

    def test_back_to_pending_reports_the_lot_again(self, client, db, lab, admin_user, supervisor):
        lot = _lot(db, lab, expires_in=200, qc=QCStatus.PENDING)
        _digest(db)
        for status in ("approved", "pending"):
            res = client.patch(f"/api/lots/{lot.id}/qc", json={"qc_status": status}, headers=_headers(supervisor))
            assert res.status_code == 200, res.text
        db.refresh(lot)
        assert lot.qc_alert_sent_at is None
        assert len(_digest(db)) == 2


class TestWhoGetsEmail:
    def test_each_lab_only_sees_its_own_lots(self, db, lab, admin_user):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        _make_user(db, other, UserRole.LAB_ADMIN, "other@test.com")
        _lot(db, lab, expires_in=5, target="CD3")
        _lot(db, other, expires_in=5, target="CD19", qc=QCStatus.PENDING)

        emails = _by_recipient(_digest(db))
        assert "CD3-PE" in emails["admin@test.com"].html
        assert "CD19" not in emails["admin@test.com"].html
        assert "CD19-PE" in emails["other@test.com"].html
        assert "CD3" not in emails["other@test.com"].html

    def test_vials_of_another_lab_are_not_counted(self, db, lab, admin_user):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        _lot(db, lab, expires_in=5, vial_lab=other)
        assert _digest(db) == []

    def test_demo_lab_never_emails(self, db, lab, admin_user):
        lab.is_demo = True
        db.commit()
        lot = _lot(db, lab, expires_in=5, qc=QCStatus.PENDING)
        assert _digest(db) == []
        assert lot.expiry_alert_sent_at is None

    def test_deleted_lab_skipped(self, db, lab, admin_user):
        lab.deleted_at = datetime.now(timezone.utc)
        db.commit()
        _lot(db, lab, expires_in=5)
        assert _digest(db) == []

    def test_lab_can_turn_it_off(self, db, lab, admin_user):
        lab.settings = {"daily_alert_email": False}
        db.commit()
        _lot(db, lab, expires_in=5)
        assert _digest(db) == []

    def test_suspended_lab_skipped(self, db, lab, admin_user):
        lab.is_active = False
        db.commit()
        _lot(db, lab, expires_in=5)
        assert _digest(db) == []

    def test_ended_trial_skipped(self, db, lab, admin_user):
        lab.billing_status = "trial"
        lab.trial_ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        db.commit()
        _lot(db, lab, expires_in=5)
        assert _digest(db) == []

    def test_lab_without_supervisors_keeps_lots_unreported(self, db, lab, tech):
        lot = _lot(db, lab, expires_in=5)
        assert _digest(db) == []
        assert lot.expiry_alert_sent_at is None

    def test_inactive_supervisor_not_emailed(self, db, lab, admin_user, supervisor):
        supervisor.is_active = False
        db.commit()
        _lot(db, lab, expires_in=5)
        assert [e.to for e in _digest(db)] == ["admin@test.com"]

    def test_user_text_is_escaped_in_body_only(self, db, lab, admin_user):
        lab.name = "Lab <b>"
        db.commit()
        _lot(db, lab, expires_in=5, lot_number="<script>")
        [email] = _digest(db)
        assert "&lt;script&gt;" in email.html
        assert "<script>" not in email.html
        assert "Lab &lt;b&gt;" in email.html


class TestEndpoint:
    def test_requires_cron_secret(self, client, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_CRON_SECRET", "s3cret")
        assert client.post("/api/internal/alert-digest").status_code == 401
        assert client.post("/api/internal/alert-digest", headers={"Authorization": "Bearer nope"}).status_code == 401

    def test_other_hours_send_nothing(self, client, db, lab, admin_user, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_CRON_SECRET", "s3cret")
        monkeypatch.setattr(internal, "ALERT_DIGEST_HOUR_UTC", (datetime.now(timezone.utc).hour + 1) % 24)
        lot = _lot(db, lab, expires_in=200, qc=QCStatus.PENDING)

        res = client.post("/api/internal/alert-digest", headers={"Authorization": "Bearer s3cret"})
        assert res.status_code == 200
        assert res.json()["emails"] == 0
        db.refresh(lot)
        assert lot.qc_alert_sent_at is None

    def test_sends_and_commits(self, client, db, lab, admin_user, monkeypatch):
        monkeypatch.setattr(settings, "INTERNAL_CRON_SECRET", "s3cret")
        monkeypatch.setattr(internal, "ALERT_DIGEST_HOUR_UTC", datetime.now(timezone.utc).hour)
        sent = []
        monkeypatch.setattr("app.routers.internal.send_order_emails", lambda emails: sent.extend(emails))
        _lot(db, lab, expires_in=200, qc=QCStatus.PENDING)

        res = client.post("/api/internal/alert-digest", headers={"Authorization": "Bearer s3cret"})
        assert res.status_code == 200
        assert res.json() == {"emails": 1}
        assert [e.to for e in sent] == ["admin@test.com"]

        res = client.post("/api/internal/alert-digest", headers={"Authorization": "Bearer s3cret"})
        assert res.json() == {"emails": 0}
