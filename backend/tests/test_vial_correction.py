"""Reverting an open: the vial can only go back into a cell of its own lab."""

import uuid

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
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab_id, name=name, rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    db.add_all([unit, cell])
    return cell


@pytest.fixture()
def opened_vial(db, lab):
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="A-1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.OPENED)
    db.add_all([antibody, lot, vial])
    db.commit()
    return vial


@pytest.fixture()
def headers(admin_token):
    return {"Authorization": f"Bearer {admin_token}"}


def _revert_open(client, headers, vial_id, cell_id):
    return client.post(
        f"/api/vials/{vial_id}/correct/revert-open?restore_cell_id={cell_id}",
        headers=headers,
        json={"note": "Opened by mistake"},
    )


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
