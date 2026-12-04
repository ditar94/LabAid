"""Storing a cocktail lot: the target cell must belong to the lot's lab."""

import uuid
from datetime import date, timedelta

import pytest

from app.models.models import (
    AuditLog,
    CocktailLot,
    CocktailRecipe,
    Lab,
    StorageCell,
    StorageUnit,
)


def _unit_with_cell(db, lab_id, name):
    """Add a one-cell storage unit to a lab and return the cell."""
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab_id, name=name, rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    db.add_all([unit, cell])
    return cell


@pytest.fixture()
def cocktail_lot(db, lab, admin_user):
    """A prepared cocktail lot in the test lab to store."""
    recipe = CocktailRecipe(id=uuid.uuid4(), lab_id=lab.id, name="Panel 1", shelf_life_days=7)
    lot = CocktailLot(
        id=uuid.uuid4(),
        lab_id=lab.id,
        recipe_id=recipe.id,
        lot_number="C-1",
        preparation_date=date.today(),
        expiration_date=date.today() + timedelta(days=7),
        created_by=admin_user.id,
    )
    db.add_all([recipe, lot])
    db.commit()
    return lot


@pytest.fixture()
def headers(admin_token):
    """The lab admin's auth headers."""
    return {"Authorization": f"Bearer {admin_token}"}


def test_store_in_own_lab_cell(client, db, lab, cocktail_lot, headers):
    cell = _unit_with_cell(db, lab.id, "Fridge")
    db.commit()

    res = client.post(
        f"/api/cocktails/lots/{cocktail_lot.id}/store",
        headers=headers,
        json={"cell_id": str(cell.id)},
    )

    assert res.status_code == 200, res.text
    db.expire_all()
    assert db.get(CocktailLot, cocktail_lot.id).location_cell_id == cell.id
    assert db.query(AuditLog).filter(AuditLog.action == "cocktail_lot.stored").count() == 1


def test_store_in_other_lab_cell_is_rejected(client, db, cocktail_lot, headers):
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    cell = _unit_with_cell(db, other.id, "Other Fridge")
    db.commit()

    res = client.post(
        f"/api/cocktails/lots/{cocktail_lot.id}/store",
        headers=headers,
        json={"cell_id": str(cell.id)},
    )

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == "Storage cell not found"
    db.expire_all()
    assert db.get(CocktailLot, cocktail_lot.id).location_cell_id is None
    assert db.query(AuditLog).filter(AuditLog.action == "cocktail_lot.stored").count() == 0
