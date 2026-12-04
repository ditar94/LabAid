"""Vial corrections: each one undoes one step, into a cell of the vial's own lab."""

import uuid
from datetime import datetime, timezone

import pytest

from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    StorageCell,
    StorageUnit,
    Vial,
    VialStatus,
)


def _unit_with_cell(db, lab_id, name):
    """Add a one-cell storage unit to a lab and return the cell."""
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab_id, name=name, rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    db.add_all([unit, cell])
    return cell


def _make_vial(db, lab, status):
    """Add a reagent, lot and one vial in the given status, with opened and depleted times set to match."""
    now = datetime.now(timezone.utc)
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="A-1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=status)
    if status in (VialStatus.OPENED, VialStatus.DEPLETED):
        vial.opened_at = now
    if status == VialStatus.DEPLETED:
        vial.depleted_at = now
    db.add_all([antibody, lot, vial])
    db.commit()
    return vial


@pytest.fixture()
def opened_vial(db, lab):
    """An opened vial in the test lab, to undo."""
    return _make_vial(db, lab, VialStatus.OPENED)


@pytest.fixture()
def headers(admin_token):
    """The lab admin's auth headers."""
    return {"Authorization": f"Bearer {admin_token}"}


def _revert_open(client, headers, vial_id, cell_id=None):
    """Undo opening a vial, optionally putting it back in a given cell."""
    query = f"?restore_cell_id={cell_id}" if cell_id else ""
    return client.post(
        f"/api/vials/{vial_id}/correct/revert-open{query}",
        headers=headers,
        json={"note": "Opened by mistake"},
    )


def _revert_deplete(client, headers, vial_id):
    """Undo marking a vial used up."""
    return client.post(
        f"/api/vials/{vial_id}/correct/revert-deplete",
        headers=headers,
        json={"note": "Depleted by mistake"},
    )


def _correction_count(db):
    """How many vial corrections the audit log holds."""
    return db.query(AuditLog).filter(AuditLog.action == "vial.corrected").count()


def test_revert_open_restores_vial_to_own_cell(client, db, lab, opened_vial, headers):
    cell = _unit_with_cell(db, lab.id, "Fridge")
    db.commit()

    res = _revert_open(client, headers, opened_vial.id, cell.id)

    assert res.status_code == 200, res.text
    db.expire_all()
    vial = db.get(Vial, opened_vial.id)
    assert vial.status == VialStatus.SEALED
    assert vial.location_cell_id == cell.id
    assert db.query(AuditLog).filter(AuditLog.action == "vial.corrected").count() == 1


def test_revert_open_rejects_other_lab_cell(client, db, opened_vial, headers):
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    cell = _unit_with_cell(db, other.id, "Other Fridge")
    db.commit()

    res = _revert_open(client, headers, opened_vial.id, cell.id)

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == "Storage cell not found"
    db.expire_all()
    vial = db.get(Vial, opened_vial.id)
    assert vial.status == VialStatus.OPENED
    assert vial.location_cell_id is None
    assert db.query(AuditLog).filter(AuditLog.action == "vial.corrected").count() == 0


def test_revert_deplete_reopens_depleted_vial(client, db, lab, headers):
    vial = _make_vial(db, lab, VialStatus.DEPLETED)

    res = _revert_deplete(client, headers, vial.id)

    assert res.status_code == 200, res.text
    db.expire_all()
    vial = db.get(Vial, vial.id)
    assert vial.status == VialStatus.OPENED
    assert vial.depleted_at is None
    assert vial.opened_at is not None
    assert _correction_count(db) == 1


@pytest.mark.parametrize("status", [VialStatus.SEALED, VialStatus.DEPLETED])
def test_revert_open_refused_unless_opened(client, db, lab, headers, status):
    vial = _make_vial(db, lab, status)

    res = _revert_open(client, headers, vial.id)

    assert res.status_code == 400, res.text
    db.expire_all()
    assert db.get(Vial, vial.id).status == status
    assert _correction_count(db) == 0


@pytest.mark.parametrize("status", [VialStatus.SEALED, VialStatus.OPENED])
def test_revert_deplete_refused_unless_depleted(client, db, lab, headers, status):
    vial = _make_vial(db, lab, status)

    res = _revert_deplete(client, headers, vial.id)

    assert res.status_code == 400, res.text
    db.expire_all()
    assert db.get(Vial, vial.id).status == status
    assert _correction_count(db) == 0


def test_sealed_counts_only_lab_can_undo_open_of_depleted_vial(client, db, lab, headers):
    lab.settings = {"sealed_counts_only": True}
    db.commit()
    vial = _make_vial(db, lab, VialStatus.DEPLETED)

    res = _revert_open(client, headers, vial.id)

    assert res.status_code == 200, res.text
    db.expire_all()
    vial = db.get(Vial, vial.id)
    assert vial.status == VialStatus.SEALED
    assert vial.opened_at is None
    assert vial.depleted_at is None
    assert _correction_count(db) == 1
