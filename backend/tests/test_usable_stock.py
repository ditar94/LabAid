"""Usable stock leaves out expired lots, and the scheduled sweep flags stock that expired.

Sealed vials only count toward an antibody's reorder point while their lot
is unexpired, not failed and not archived. Because a lot expires without
anyone acting, the hourly /api/internal/flag-low-stock job creates the
order request instead of a vial action.
"""

import uuid
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from app.core.config import settings
from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    ReagentOrder,
    ReagentOrderStatus,
    UserRole,
    Vial,
    VialStatus,
)
from app.services import order_service
from tests.test_orders import _make_user

CRON = {"Authorization": "Bearer cron-secret"}


@pytest.fixture()
def sent(monkeypatch):
    """Capture low-stock emails the sweep sends instead of sending them."""
    captured = []
    monkeypatch.setattr("app.routers.internal.send_order_emails", lambda emails: captured.extend(emails))
    return captured


def _antibody(db, lab, *, threshold=2, approved_threshold=None):
    """Add a reagent with the given reorder level and approved-stock reorder level."""
    ab = Antibody(
        id=uuid.uuid4(), lab_id=lab.id, target="CD8", fluorochrome="APC",
        low_stock_threshold=threshold, approved_low_threshold=approved_threshold,
    )
    db.add(ab)
    db.commit()
    return ab


def _lot(db, lab, ab, *, sealed, expiration_date=None, qc=QCStatus.APPROVED):
    """Add a lot with `sealed` sealed vials, an optional expiry and a QC status."""
    lot = Lot(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number=f"L-{uuid.uuid4().hex[:6]}",
        expiration_date=expiration_date, qc_status=qc,
    )
    db.add(lot)
    db.add_all(Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED) for _ in range(sealed))
    db.commit()
    return lot


def _sweep(client):
    """Run the scheduled low-stock sweep as the cron would."""
    with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"):
        return client.post("/api/internal/flag-low-stock", headers=CRON)


def _orders(db, ab):
    """Every order for a reagent."""
    return db.query(ReagentOrder).filter(ReagentOrder.antibody_id == ab.id).all()


YESTERDAY = date.today() - timedelta(days=1)


class TestUsableStockCount:
    """Stock counts leave out vials that can't be used: expired, failed QC or archived lots."""
    def test_expired_lot_does_not_count(self, db, lab):
        ab = _antibody(db, lab)
        _lot(db, lab, ab, sealed=5, expiration_date=YESTERDAY)
        _lot(db, lab, ab, sealed=1, expiration_date=date.today())

        assert order_service.sealed_stock(db, ab) == 1

    def test_failed_and_archived_lots_do_not_count(self, db, lab):
        ab = _antibody(db, lab)
        _lot(db, lab, ab, sealed=5, qc=QCStatus.FAILED)
        archived = _lot(db, lab, ab, sealed=5)
        archived.is_archived = True
        _lot(db, lab, ab, sealed=2, qc=QCStatus.PENDING)
        db.commit()

        assert order_service.sealed_stock(db, ab) == 2

    def test_low_stock_endpoint_ignores_expired_vials(self, client, db, lab, auth_headers):
        expired_only = _antibody(db, lab)
        _lot(db, lab, expired_only, sealed=5, expiration_date=YESTERDAY)
        stocked = _antibody(db, lab)
        _lot(db, lab, stocked, sealed=5, expiration_date=date.today() + timedelta(days=30))

        res = client.get("/api/antibodies/low-stock", headers=auth_headers)

        assert res.status_code == 200, res.text
        assert {a["id"] for a in res.json()} == {str(expired_only.id)}

    def test_approved_threshold_ignores_expired_vials(self, client, db, lab, auth_headers):
        ab = _antibody(db, lab, threshold=None, approved_threshold=2)
        _lot(db, lab, ab, sealed=5, expiration_date=YESTERDAY)

        res = client.get("/api/antibodies/low-stock", headers=auth_headers)

        assert [a["id"] for a in res.json()] == [str(ab.id)]


class TestScheduledSweep:
    """The scheduled sweep requests an order when stock expired into low stock, once per reagent
    and never again after a rejection, under each lab's own admin, skipping labs that can't
    receive it.
    """
    def test_requires_cron_secret(self, client):
        with patch.object(settings, "INTERNAL_CRON_SECRET", "cron-secret"):
            assert client.post("/api/internal/flag-low-stock").status_code == 401

    def test_expired_stock_requests_an_order(self, client, db, lab, admin_user, sent):
        ab = _antibody(db, lab, threshold=2)
        _lot(db, lab, ab, sealed=5, expiration_date=YESTERDAY)

        res = _sweep(client)

        assert res.status_code == 200, res.text
        [order] = _orders(db, ab)
        assert order.requested_by == admin_user.id
        entry = db.query(AuditLog).filter(AuditLog.action == "reagent_order.flagged_low_stock").one()
        assert entry.note.endswith("(scheduled stock check)")
        assert entry.lab_id == lab.id
        assert [e.to for e in sent] == [admin_user.email]

    def test_rerun_does_not_stack_orders(self, client, db, lab, admin_user, sent):
        ab = _antibody(db, lab, threshold=2)
        _lot(db, lab, ab, sealed=5, expiration_date=YESTERDAY)

        _sweep(client)
        _sweep(client)

        assert len(_orders(db, ab)) == 1

    def test_rejected_request_not_recreated(self, client, db, lab, admin_user, sent):
        ab = _antibody(db, lab, threshold=2)
        _lot(db, lab, ab, sealed=5, expiration_date=YESTERDAY)
        _sweep(client)
        [order] = _orders(db, ab)
        order.status = ReagentOrderStatus.REJECTED
        db.commit()
        sent.clear()

        _sweep(client)

        assert len(_orders(db, ab)) == 1
        assert sent == []

    def test_low_without_recent_expiry_left_alone(self, client, db, lab, admin_user, sent):
        """Stock that has been low for a while was a choice, not an overnight drop."""
        long_expired = _antibody(db, lab, threshold=2)
        _lot(db, lab, long_expired, sealed=5, expiration_date=date.today() - timedelta(days=10))
        never_stocked = _antibody(db, lab, threshold=2)

        _sweep(client)

        assert _orders(db, long_expired) == []
        assert _orders(db, never_stocked) == []

    def test_lot_expiring_today_not_yet_swept(self, client, db, lab, admin_user, sent):
        ab = _antibody(db, lab, threshold=10)
        _lot(db, lab, ab, sealed=5, expiration_date=date.today())

        _sweep(client)

        assert _orders(db, ab) == []

    def test_stocked_antibody_left_alone(self, client, db, lab, admin_user, sent):
        ab = _antibody(db, lab, threshold=2)
        _lot(db, lab, ab, sealed=5, expiration_date=date.today() + timedelta(days=30))

        _sweep(client)

        assert _orders(db, ab) == []

    def test_each_lab_ordered_under_its_own_admin(self, client, db, lab, admin_user, sent):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        other_admin = _make_user(db, other, UserRole.LAB_ADMIN, "admin@other.com")
        mine = _antibody(db, lab)
        theirs = _antibody(db, other)
        _lot(db, lab, mine, sealed=2, expiration_date=YESTERDAY)
        _lot(db, other, theirs, sealed=2, expiration_date=YESTERDAY)

        _sweep(client)

        assert [o.requested_by for o in _orders(db, mine)] == [admin_user.id]
        assert [o.requested_by for o in _orders(db, theirs)] == [other_admin.id]
        assert [o.lab_id for o in _orders(db, theirs)] == [other.id]

    @pytest.mark.parametrize("change", ["suspended", "trial_over", "no_admin"])
    def test_skipped_labs(self, client, db, lab, admin_user, sent, change):
        ab = _antibody(db, lab)
        _lot(db, lab, ab, sealed=2, expiration_date=YESTERDAY)
        if change == "suspended":
            lab.is_active = False
        elif change == "trial_over":
            lab.billing_status = "trial"
            lab.trial_ends_at = datetime.now(timezone.utc) - timedelta(days=1)
        else:
            admin_user.role = UserRole.SUPERVISOR
        db.commit()

        _sweep(client)

        assert _orders(db, ab) == []

    def test_demo_lab_in_use_requests_without_email(self, client, db, lab, admin_user, sent):
        _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        lab.is_demo = True
        ab = _antibody(db, lab)
        _lot(db, lab, ab, sealed=2, expiration_date=YESTERDAY)

        _sweep(client)

        assert [o.requested_by for o in _orders(db, ab)] == [admin_user.id]
        assert sent == []
