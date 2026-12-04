"""Antibody stock counts: the count sheet, and saving counted numbers back into LabAid."""

import uuid

import pytest

from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    ReagentOrder,
    StorageCell,
    StorageUnit,
    UserRole,
    Vial,
    VialStatus,
)
from app.core.security import create_access_token
from tests.test_orders import _headers, _make_user


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture low-stock emails the count triggers instead of sending them."""
    captured = []
    monkeypatch.setattr("app.routers.stock_count.send_order_emails", lambda emails: captured.extend(emails))
    return captured


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, who does the count."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


def _fridge(db, lab, name="Fridge", cells=6):
    """Add a one-row storage unit with `cells` empty cells."""
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name=name, rows=1, cols=cells)
    db.add(unit)
    db.add_all(StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=c, label=f"A{c + 1}") for c in range(cells))
    db.commit()
    return unit


def _lot(db, lab, unit=None, *, sealed=0, unplaced=0, threshold=None, number="L-1"):
    """Add a reagent and approved lot with `sealed` vials placed in the unit and `unplaced`
    vials with no cell.
    """
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE", low_stock_threshold=threshold)
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number=number, qc_status=QCStatus.APPROVED)
    db.add_all([ab, lot])
    cells = (
        db.query(StorageCell).filter(StorageCell.storage_unit_id == unit.id).order_by(StorageCell.col).all()
        if unit else []
    )
    used = {v.location_cell_id for v in db.query(Vial).filter(Vial.location_cell_id.isnot(None))}
    free = [c for c in cells if c.id not in used]
    db.add_all(Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED, location_cell_id=free[i].id)
               for i in range(sealed))
    db.add_all(Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED) for _ in range(unplaced))
    db.commit()
    return lot


def _sealed(db, lot):
    """A lot's sealed vials."""
    return db.query(Vial).filter(Vial.lot_id == lot.id, Vial.status == VialStatus.SEALED).all()


def _save(client, user, entries, note="Monthly count", headers=None):
    """Save a count through the API."""
    return client.post("/api/stock-count/", headers=headers or _headers(user), json={"entries": entries, "note": note})


def _entry(lot, unit, counted):
    """One counted row: a lot in a storage unit (or unplaced) and the number found."""
    return {"lot_id": str(lot.id), "storage_unit_id": str(unit.id) if unit else None, "counted": counted}


class TestSheet:
    """The count sheet: one row per lot per storage unit, this lab only, and as a PDF."""
    def test_rows_per_lot_and_unit(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2, unplaced=1)

        rows = client.get("/api/stock-count/sheet", headers=_headers(tech)).json()

        assert [(r["location"], r["in_labaid"], r["cells"]) for r in rows] == [
            ("Fridge", 2, "A1, A2"), ("No location", 1, ""),
        ]
        assert {r["lot_id"] for r in rows} == {str(lot.id)}

    def test_other_labs_vials_excluded(self, client, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        _lot(db, other, _fridge(db, other, "Their Fridge"), sealed=2)

        assert client.get("/api/stock-count/sheet", headers=_headers(tech)).json() == []

    def test_pdf(self, client, db, lab, tech):
        _lot(db, lab, _fridge(db, lab), sealed=2)

        res = client.get("/api/stock-count/sheet.pdf", headers=_headers(tech))

        assert res.status_code == 200
        assert res.content.startswith(b"%PDF")


class TestSaveCounts:
    """Saving a count: shortfalls deplete vials from the last cells, surpluses are received
    (to temporary storage if the unit is full), differences need a reason, everything is
    audited, and other labs' lots and units are refused.
    """
    def test_matching_count_changes_nothing_but_is_audited(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)

        res = _save(client, tech, [_entry(lot, fridge, 2)], note="Monthly count")

        assert res.json() == {"counted": 1, "changed": 0, "to_temporary": 0}
        assert len(_sealed(db, lot)) == 2
        entry = db.query(AuditLog).filter(AuditLog.action == "lot.counted", AuditLog.entity_id == lot.id).one()
        assert entry.note == "Monthly count"
        assert entry.user_id == tech.id

    def test_shortfall_depletes_last_cells(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=3)

        res = _save(client, tech, [_entry(lot, fridge, 1)])

        assert res.json()["changed"] == 1
        db.expire_all()
        remaining = _sealed(db, lot)
        assert [db.get(StorageCell, v.location_cell_id).label for v in remaining] == ["A1"]
        notes = [a.note for a in db.query(AuditLog).filter(AuditLog.action == "vial.depleted")]
        assert notes == ["Stock count: not found on the shelf"] * 2

    def test_surplus_received_into_unit(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=1)

        _save(client, tech, [_entry(lot, fridge, 3)])

        db.expire_all()
        cells = {db.get(StorageCell, v.location_cell_id).storage_unit_id for v in _sealed(db, lot)}
        assert len(_sealed(db, lot)) == 3 and cells == {fridge.id}

    def test_surplus_that_does_not_fit_goes_to_temporary_storage(self, client, db, lab, tech):
        fridge = _fridge(db, lab, cells=3)
        temp = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Temporary Storage", rows=1, cols=1, is_temporary=True)
        db.add(temp)
        db.commit()
        lot = _lot(db, lab, fridge, sealed=1)

        res = _save(client, tech, [_entry(lot, fridge, 5)])

        assert res.status_code == 200 and res.json()["to_temporary"] == 2
        db.expire_all()
        units = [db.get(StorageCell, v.location_cell_id).storage_unit_id for v in _sealed(db, lot)]
        assert sorted(units.count(u) for u in (fridge.id, temp.id)) == [2, 3]

    def test_other_labs_unit_refused(self, client, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        lot = _lot(db, lab)
        their_unit = _fridge(db, other, "Their Fridge")

        assert _save(client, tech, [_entry(lot, their_unit, 2)]).status_code == 404
        db.expire_all()
        assert _sealed(db, lot) == []

    def test_unplaced_vials_counted_separately(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2, unplaced=2)

        _save(client, tech, [_entry(lot, None, 0)])

        db.expire_all()
        assert len(_sealed(db, lot)) == 2
        assert all(v.location_cell_id for v in _sealed(db, lot))

    def test_shortfall_flags_low_stock(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=3, threshold=2)

        _save(client, tech, [_entry(lot, fridge, 1)])

        assert db.query(ReagentOrder).filter(ReagentOrder.antibody_id == lot.antibody_id).count() == 1

    def test_read_only_cannot_save(self, client, db, lab):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)

        assert _save(client, viewer, [_entry(lot, fridge, 0)]).status_code == 403
        assert len(_sealed(db, lot)) == 2

    def test_other_labs_lot_refused_and_nothing_saved(self, client, db, lab, tech):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        fridge = _fridge(db, lab)
        mine = _lot(db, lab, fridge, sealed=2)
        their_unit = _fridge(db, other, "Their Fridge")
        theirs = _lot(db, other, their_unit, sealed=2, number="L-X")

        res = _save(client, tech, [_entry(mine, fridge, 0), _entry(theirs, their_unit, 0)])

        assert res.status_code == 404
        db.expire_all()
        assert len(_sealed(db, mine)) == 2 and len(_sealed(db, theirs)) == 2

    def test_differences_need_a_reason(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=3)

        res = _save(client, tech, [_entry(lot, fridge, 1)], note="  ")

        assert res.status_code == 400
        db.expire_all()
        assert len(_sealed(db, lot)) == 3
        assert db.query(AuditLog).filter(AuditLog.action == "lot.counted").count() == 0

    def test_matching_count_needs_no_reason(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)

        assert _save(client, tech, [_entry(lot, fridge, 2)], note=None).status_code == 200

    def test_shortfall_does_not_count_as_opened(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)

        _save(client, tech, [_entry(lot, fridge, 0)])

        db.expire_all()
        gone = db.query(Vial).filter(Vial.lot_id == lot.id).all()
        assert all(v.status == VialStatus.DEPLETED and v.opened_at is None and v.opened_by is None for v in gone)

    def test_support_count_is_flagged(self, client, db, lab, super_admin):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)
        token = create_access_token({
            "sub": str(super_admin.id), "lab_id": str(lab.id),
            "role": super_admin.role.value, "impersonating": True,
        })

        res = _save(client, None, [_entry(lot, fridge, 1)], headers={"Authorization": f"Bearer {token}"})

        assert res.status_code == 200
        rows = db.query(AuditLog).filter(AuditLog.action.in_(["lot.counted", "vial.depleted"])).all()
        assert {r.action for r in rows} == {"lot.counted", "vial.depleted"}
        assert all(r.is_support_action for r in rows)

    def test_super_admin_without_a_lab_refused(self, client, super_admin):
        headers = {"Authorization": f"Bearer {create_access_token({'sub': str(super_admin.id), 'role': 'super_admin'})}"}
        assert client.get("/api/stock-count/sheet", headers=headers).status_code == 400
        assert client.get("/api/stock-count/sheet.pdf", headers=headers).status_code == 400
        assert client.post("/api/stock-count/", headers=headers, json={"entries": [
            {"lot_id": str(uuid.uuid4()), "storage_unit_id": None, "counted": 0}]}).status_code == 400

    def test_duplicate_rows_refused(self, client, db, lab, tech):
        fridge = _fridge(db, lab)
        lot = _lot(db, lab, fridge, sealed=2)

        assert _save(client, tech, [_entry(lot, fridge, 1), _entry(lot, fridge, 1)]).status_code == 400
