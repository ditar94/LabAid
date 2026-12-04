"""After a lot passes QC, only a supervisor can change its lot number or expiry, with a reason.

QC approval was given for a specific lot number and expiration date, so a
later change must be deliberate and traceable. Before approval, the person
receiving can still fix a typo.
"""

import uuid
from datetime import date, timedelta

import pytest

from app.models.models import (
    Antibody,
    AuditLog,
    Lot,
    QCStatus,
    ReagentOrder,
    ReagentOrderStatus,
    UserRole,
    Vial,
    VialStatus,
)
from tests.test_orders import _headers, _make_user

EXPIRES = date.today() + timedelta(days=200)


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture low-stock emails an edit triggers instead of sending them."""
    captured = []
    monkeypatch.setattr("app.routers.lots.send_order_emails", lambda emails: captured.extend(emails))
    return captured


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, who can fix a lot only before QC approval."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def supervisor(db, lab):
    """A supervisor in the test lab, who can change an approved lot with a reason."""
    return _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")


def _lot(db, lab, qc_status, *, threshold=None, sealed=0):
    """Add a reagent and one lot with the given QC status, reorder level and sealed vials."""
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD56", fluorochrome="PE", low_stock_threshold=threshold)
    lot = Lot(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number="L-1",
        vendor_barcode="BC-1", expiration_date=EXPIRES, qc_status=qc_status,
    )
    db.add_all([ab, lot])
    db.add_all(Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED) for _ in range(sealed))
    db.commit()
    return lot


def _edit(client, user, lot, **fields):
    """Edit a lot through the API as the given user."""
    return client.patch(f"/api/lots/{lot.id}", headers=_headers(user), json=fields)


def _update_note(db, lot):
    """The note on the lot's update audit row, where the reason is kept."""
    return db.query(AuditLog).filter(AuditLog.action == "lot.update", AuditLog.entity_id == lot.id).one().note


class TestBeforeApproval:
    """Before QC approval a tech can still correct a lot's number and expiry."""
    def test_tech_can_fix_pending_lot(self, client, db, lab, tech):
        lot = _lot(db, lab, QCStatus.PENDING)

        res = _edit(client, tech, lot, lot_number="L-1A", expiration_date=(EXPIRES + timedelta(days=1)).isoformat())

        assert res.status_code == 200, res.text
        assert res.json()["lot_number"] == "L-1A"


class TestAfterApproval:
    """After QC approval the lot number and expiry are locked for techs, and a supervisor's
    change needs a reason that is audited. The barcode stays editable.
    """
    @pytest.mark.parametrize("field,value", [
        ("lot_number", "L-2"),
        ("expiration_date", (EXPIRES + timedelta(days=30)).isoformat()),
    ])
    def test_tech_cannot_change_identity(self, client, db, lab, tech, field, value):
        lot = _lot(db, lab, QCStatus.APPROVED)

        res = _edit(client, tech, lot, **{field: value, "reason": "Typo"})

        assert res.status_code == 403
        db.expire_all()
        assert (db.get(Lot, lot.id).lot_number, db.get(Lot, lot.id).expiration_date) == ("L-1", EXPIRES)

    def test_tech_can_still_change_barcode_and_resend_same_values(self, client, db, lab, tech):
        lot = _lot(db, lab, QCStatus.APPROVED)

        res = _edit(client, tech, lot, lot_number="L-1", expiration_date=EXPIRES.isoformat(), vendor_barcode="BC-2")

        assert res.status_code == 200, res.text
        assert res.json()["vendor_barcode"] == "BC-2"

    def test_supervisor_needs_reason(self, client, db, lab, supervisor):
        lot = _lot(db, lab, QCStatus.APPROVED)

        assert _edit(client, supervisor, lot, lot_number="L-2").status_code == 400
        assert _edit(client, supervisor, lot, lot_number="L-2", reason="   ").status_code == 400
        db.expire_all()
        assert db.get(Lot, lot.id).lot_number == "L-1"

    def test_supervisor_change_records_reason(self, client, db, lab, supervisor):
        lot = _lot(db, lab, QCStatus.APPROVED)

        res = _edit(client, supervisor, lot, lot_number="L-2", reason=" Label misread at receiving ")

        assert res.status_code == 200, res.text
        assert res.json()["lot_number"] == "L-2"
        assert _update_note(db, lot) == "Label misread at receiving"

    def test_earlier_expiry_flags_low_stock(self, client, db, lab, supervisor):
        lot = _lot(db, lab, QCStatus.APPROVED, threshold=2, sealed=2)
        yesterday = date.today() - timedelta(days=1)

        res = _edit(client, supervisor, lot, expiration_date=yesterday.isoformat(), reason="Vendor recall notice")

        assert res.status_code == 200, res.text
        orders = db.query(ReagentOrder).filter(ReagentOrder.antibody_id == lot.antibody_id).all()
        assert [o.status for o in orders] == [ReagentOrderStatus.REQUESTED]
