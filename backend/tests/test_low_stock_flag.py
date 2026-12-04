"""Low stock flagging: an order request is added when an antibody's sealed stock drops below its reorder point."""

import uuid

import pytest

from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    ReagentOrder,
    ReagentOrderStatus,
    StorageCell,
    StorageUnit,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from app.services import order_service
from tests.test_orders import _headers, _make_user


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture order emails from the vial and lot routers instead of sending them."""
    captured = []
    for module in ("app.routers.vials", "app.routers.lots"):
        monkeypatch.setattr(f"{module}.send_order_emails", lambda emails: captured.extend(emails))
    return captured


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, whose opening of vials can trigger an order request."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


def _stock(db, lab, *, threshold=3, sealed=3, reorder_quantity=None, qc=QCStatus.APPROVED):
    """An antibody with one lot of `sealed` vials, each in its own storage cell."""
    ab = Antibody(
        id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE", vendor="BioLegend",
        catalog_number="300408", low_stock_threshold=threshold, reorder_quantity=reorder_quantity,
    )
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number="L-1", qc_status=qc)
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Fridge", rows=1, cols=max(sealed, 1))
    db.add_all([ab, lot, unit])
    cells = []
    for i in range(sealed):
        cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=i, label=f"A{i + 1}")
        vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED, location_cell_id=cell.id)
        db.add_all([cell, vial])
        cells.append((vial, cell))
    db.commit()
    return ab, lot, cells


def _open(client, headers, vial, cell):
    """Open one vial through the API and check it succeeded."""
    res = client.post(f"/api/vials/{vial.id}/open", json={"cell_id": str(cell.id)}, headers=headers)
    assert res.status_code == 200, res.text
    return res


def _orders(db, ab):
    """Every order for a reagent."""
    return db.query(ReagentOrder).filter(ReagentOrder.antibody_id == ab.id).all()


class TestOpeningVials:
    """Opening a vial that drops sealed stock below the reorder point requests an order,
    once while one is open, for the reagent's order quantity.
    """
    def test_dropping_below_reorder_point_requests_an_order(self, client, db, lab, admin_user, tech, sent):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])

        [order] = _orders(db, ab)
        assert order.status == ReagentOrderStatus.REQUESTED
        assert order.lab_id == lab.id
        assert (order.vendor, order.catalog_number, order.quantity) == ("BioLegend", "300408", 3)
        assert order.requested_by == tech.id
        assert order.notes == "Low stock: flagged by LabAid when sealed vials fell to 2 (reorder at 3)"

        audit = db.query(AuditLog).filter(AuditLog.action == "reagent_order.flagged_low_stock").one()
        assert audit.entity_id == order.id
        assert audit.user_id == tech.id
        assert audit.note == "Flagged for ordering: 2 sealed left, reorder at 3"

        assert [e.to for e in sent] == [admin_user.email]
        assert sent[0].subject == "LabAid: CD3-PE needs ordering"
        assert "down to 2 sealed vials (reorder at 3)" in sent[0].html
        assert "waiting for approval" in sent[0].html

    def test_stock_at_reorder_point_requests_nothing(self, client, db, lab, tech, sent):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=4)
        _open(client, _headers(tech), *cells[0])
        assert _orders(db, ab) == []
        assert sent == []

    def test_open_order_prevents_a_second_request(self, client, db, lab, tech, sent):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])
        _open(client, _headers(tech), *cells[1])
        assert len(_orders(db, ab)) == 1

    def test_closed_order_does_not_count_as_open(self, client, db, lab, tech):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])
        [first] = _orders(db, ab)
        first.status = ReagentOrderStatus.CANCELLED
        db.commit()
        _open(client, _headers(tech), *cells[1])
        assert sorted(o.status.value for o in _orders(db, ab)) == ["cancelled", "requested"]

    def test_uses_the_antibody_reorder_quantity(self, client, db, lab, tech):
        ab, _, cells = _stock(db, lab, threshold=2, sealed=2, reorder_quantity=10)
        _open(client, _headers(tech), *cells[0])
        assert _orders(db, ab)[0].quantity == 10

    def test_lab_without_approval_gets_an_approved_order(self, client, db, lab, admin_user, tech, sent):
        lab.settings = {"order_approval_required": False}
        db.commit()
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])
        assert _orders(db, ab)[0].status == ReagentOrderStatus.APPROVED
        assert "ready to order" in sent[0].html

    def test_bulk_open_requests_an_order(self, client, db, lab, tech):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        res = client.post(
            "/api/vials/bulk-open", json={"cell_ids": [str(cells[0][1].id), str(cells[1][1].id)]}, headers=_headers(tech),
        )
        assert res.status_code == 200, res.text
        [order] = _orders(db, ab)
        assert order.quantity == 3


class TestFailures:
    """A failure while flagging low stock never fails the vial being opened."""
    def test_flagging_failure_does_not_fail_the_open(self, client, db, lab, tech, sent, monkeypatch):
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)

        def boom(*args, **kwargs):
            raise RuntimeError("lock timeout")

        monkeypatch.setattr(order_service, "sealed_stock", boom)
        vial, cell = cells[0]
        res = client.post(f"/api/vials/{vial.id}/open", json={"cell_id": str(cell.id)}, headers=_headers(tech))
        assert res.status_code == 200
        assert res.json()["status"] == "opened"
        db.expire_all()
        assert db.get(Vial, vial.id).status == VialStatus.OPENED
        assert _orders(db, ab) == []
        assert sent == []


class TestWhenNothingIsRequested:
    """No request when the lab turned it off, the reagent has no reorder point or is
    archived; demo labs get the request without email.
    """
    def test_lab_can_turn_it_off(self, client, db, lab, tech, sent):
        lab.settings = {"flag_low_stock": False}
        db.commit()
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])
        assert _orders(db, ab) == []
        assert sent == []

    def test_demo_labs_request_without_email(self, client, db, lab, tech, sent):
        """A demo visitor sees the request on the Orders page, but nobody is emailed."""
        lab.is_demo = True
        db.commit()
        _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        ab, _, cells = _stock(db, lab, threshold=3, sealed=3)
        _open(client, _headers(tech), *cells[0])
        assert [o.status for o in _orders(db, ab)] == [ReagentOrderStatus.REQUESTED]
        assert sent == []

    def test_no_reorder_point_means_no_request(self, client, db, lab, tech):
        ab, _, cells = _stock(db, lab, threshold=None, sealed=1)
        _open(client, _headers(tech), *cells[0])
        assert _orders(db, ab) == []

    def test_archived_antibody_is_skipped(self, db, lab, tech):
        ab, _, _ = _stock(db, lab, threshold=3, sealed=0)
        ab.is_active = False
        db.commit()
        assert order_service.flag_low_stock(db, tech, {ab.id}) == []
        assert _orders(db, ab) == []


class TestLabScoping:
    """Only the lab's own reagents, lots, vials and open orders are considered."""
    def test_other_labs_antibody_is_ignored(self, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        ab, _, _ = _stock(db, other, threshold=3, sealed=0)
        assert order_service.flag_low_stock(db, tech, {ab.id}) == []
        assert _orders(db, ab) == []

    def test_other_labs_lots_are_not_looked_up(self, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        _, other_lot, _ = _stock(db, other, threshold=3, sealed=0)
        assert order_service.antibody_ids_for_lots(db, lab.id, {other_lot.id}) == set()

    def test_other_labs_open_order_does_not_block(self, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        other_user = User(
            id=uuid.uuid4(), lab_id=other.id, email="x@other.com", hashed_password="x", full_name="X",
            role=UserRole.TECH, is_active=True,
        )
        db.add_all([other, other_user])
        db.commit()
        ab, _, _ = _stock(db, lab, threshold=3, sealed=0)
        db.add(ReagentOrder(
            lab_id=other.id, antibody_id=ab.id, quantity=1, status=ReagentOrderStatus.REQUESTED, requested_by=other_user.id,
        ))
        db.commit()
        order_service.flag_low_stock(db, tech, {ab.id})
        assert [o.lab_id for o in _orders(db, ab) if o.lab_id == lab.id] == [lab.id]

    def test_other_labs_vials_do_not_count_as_stock(self, db, lab, tech):
        ab, _, _ = _stock(db, lab, threshold=3, sealed=0)
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        stray = Lot(id=uuid.uuid4(), lab_id=other.id, antibody_id=ab.id, lot_number="X", qc_status=QCStatus.APPROVED)
        db.add_all([other, stray])
        db.add_all([Vial(id=uuid.uuid4(), lab_id=other.id, lot_id=stray.id, status=VialStatus.SEALED) for _ in range(5)])
        db.commit()
        order_service.flag_low_stock(db, tech, {ab.id})
        assert len(_orders(db, ab)) == 1


class TestLotChanges:
    """Archiving a lot, failing its QC or depleting it can drop stock below the reorder
    point and request an order; vials pending QC still count as stock.
    """
    def test_archiving_a_lot_requests_an_order(self, client, db, lab, auth_headers):
        ab, lot, _ = _stock(db, lab, threshold=2, sealed=3)
        res = client.patch(f"/api/lots/{lot.id}/archive", json={}, headers=auth_headers)
        assert res.status_code == 200, res.text
        assert len(_orders(db, ab)) == 1

    def test_unarchiving_requests_nothing(self, client, db, lab, auth_headers):
        ab, lot, _ = _stock(db, lab, threshold=3, sealed=1)
        lot.is_archived = True
        db.commit()
        client.patch(f"/api/lots/{lot.id}/archive", json={}, headers=auth_headers)
        assert _orders(db, ab) == []

    def test_failing_qc_requests_an_order(self, client, db, lab, auth_headers):
        ab, lot, _ = _stock(db, lab, threshold=2, sealed=3, qc=QCStatus.PENDING)
        res = client.patch(f"/api/lots/{lot.id}/qc", json={"qc_status": "failed", "note": "MFI shift"}, headers=auth_headers)
        assert res.status_code == 200, res.text
        assert len(_orders(db, ab)) == 1

    def test_pending_qc_vials_count_as_stock(self, db, lab, tech):
        ab, _, _ = _stock(db, lab, threshold=2, sealed=3, qc=QCStatus.PENDING)
        order_service.flag_low_stock(db, tech, {ab.id})
        assert _orders(db, ab) == []

    def test_depleting_the_whole_lot_requests_an_order(self, client, db, lab, auth_headers):
        ab, lot, _ = _stock(db, lab, threshold=2, sealed=3)
        res = client.post(f"/api/lots/{lot.id}/deplete-all-lot", headers=auth_headers)
        assert res.status_code == 200, res.text
        assert len(_orders(db, ab)) == 1
