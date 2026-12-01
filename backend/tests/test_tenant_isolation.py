"""A user in one lab must not be able to read or change another lab's records."""

import uuid
from datetime import date, timedelta

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    CocktailLot,
    CocktailRecipe,
    Lab,
    Lot,
    LotDocument,
    StorageCell,
    StorageUnit,
    SupportTicket,
    User,
    UserRole,
    Vial,
    VialStatus,
)


@pytest.fixture()
def other_lab(db):
    """A second lab with one of each record type."""
    lab = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={"storage_enabled": True})
    user = User(
        id=uuid.uuid4(),
        lab_id=lab.id,
        email="other@test.com",
        hashed_password=hash_password("password123"),
        full_name="Other Admin",
        role=UserRole.LAB_ADMIN,
        is_active=True,
        must_change_password=False,
    )
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD45", fluorochrome="FITC")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="B-123")
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Other Fridge", rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)
    ticket = SupportTicket(
        id=uuid.uuid4(), lab_id=lab.id, user_id=user.id, subject="Help", message="Private"
    )
    recipe = CocktailRecipe(id=uuid.uuid4(), lab_id=lab.id, name="Panel 1", shelf_life_days=7)
    cocktail_lot = CocktailLot(
        id=uuid.uuid4(),
        lab_id=lab.id,
        recipe_id=recipe.id,
        lot_number="C-1",
        preparation_date=date.today(),
        expiration_date=date.today() + timedelta(days=7),
        created_by=user.id,
    )
    document = LotDocument(
        id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, user_id=user.id,
        file_path="other/qc.pdf", file_name="qc.pdf",
    )
    db.add_all([lab, user, antibody, lot, unit, cell, vial, ticket, recipe, cocktail_lot, document])
    db.commit()
    return {
        "lab": lab,
        "antibody": antibody.id,
        "lot": lot.id,
        "unit": unit.id,
        "cell": cell.id,
        "document": document.id,
        "vial": vial.id,
        "ticket": ticket.id,
        "recipe": recipe.id,
        "cocktail_lot": cocktail_lot.id,
    }


@pytest.fixture()
def headers(db, lab, admin_token):
    lab.settings = {"storage_enabled": True}
    db.commit()
    return {"Authorization": f"Bearer {admin_token}"}


CROSS_LAB_REQUESTS = [
    ("GET", "/api/antibodies/{antibody}", None),
    ("PATCH", "/api/antibodies/{antibody}", {"target": "Hijacked"}),
    ("PATCH", "/api/antibodies/{antibody}/archive", None),
    ("GET", "/api/lots/{lot}", None),
    ("PATCH", "/api/lots/{lot}", {"lot_number": "Hijacked"}),
    ("PATCH", "/api/lots/{lot}/qc", {"qc_status": "approved"}),
    ("PATCH", "/api/lots/{lot}/archive", None),
    ("POST", "/api/lots/{lot}/deplete-all", None),
    ("POST", "/api/vials/{vial}/open", {"cell_id": "{cell}"}),
    ("POST", "/api/vials/{vial}/deplete", None),
    ("GET", "/api/storage/units/{unit}/grid", None),
    ("GET", "/api/storage/units/{unit}/available-slots", None),
    ("DELETE", "/api/storage/units/{unit}", None),
    ("GET", "/api/documents/{document}", None),
    ("DELETE", "/api/documents/{document}", None),
    ("GET", "/api/tickets/{ticket}", None),
    ("POST", "/api/tickets/{ticket}/replies", {"message": "Hijacked"}),
    ("GET", "/api/cocktails/recipes/{recipe}", None),
    ("PATCH", "/api/cocktails/recipes/{recipe}", {"name": "Hijacked"}),
    ("GET", "/api/cocktails/lots/{cocktail_lot}", None),
    ("POST", "/api/cocktails/lots/{cocktail_lot}/deplete", None),
]


@pytest.mark.parametrize("method,path,body", CROSS_LAB_REQUESTS)
def test_cannot_access_other_lab_records(client, headers, other_lab, method, path, body):
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    url = path.format(**ids)
    res = client.request(method, url, headers=headers, json=_fill(body, ids))
    assert res.status_code in (403, 404), f"{method} {url} returned {res.status_code}: {res.text}"


def _fill(body, ids):
    if body is None:
        return None
    return {k: v.format(**ids) if isinstance(v, str) else v for k, v in body.items()}


def test_other_lab_records_unchanged(client, db, headers, other_lab):
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    for method, path, body in CROSS_LAB_REQUESTS:
        client.request(method, path.format(**ids), headers=headers, json=_fill(body, ids))
    db.expire_all()
    assert db.get(Antibody, ids["antibody"]).target == "CD45"
    assert db.get(Antibody, ids["antibody"]).is_active
    assert db.get(Lot, ids["lot"]).lot_number == "B-123"
    assert db.get(Vial, ids["vial"]).status == VialStatus.SEALED
    assert db.get(StorageUnit, ids["unit"]) is not None
    assert db.get(CocktailRecipe, ids["recipe"]).name == "Panel 1"
    assert not db.get(LotDocument, ids["document"]).is_deleted


def test_lot_documents_list_excludes_other_lab(client, headers, other_lab):
    res = client.get(f"/api/documents/lots/{other_lab['lot']}", headers=headers)
    assert res.status_code in (200, 403, 404)
    assert str(other_lab["document"]) not in res.text


@pytest.mark.parametrize(
    "path",
    ["/api/antibodies/", "/api/lots/", "/api/storage/units", "/api/tickets/", "/api/cocktails/recipes"],
)
def test_lists_exclude_other_lab(client, headers, other_lab, path):
    res = client.get(path, headers=headers)
    assert res.status_code == 200, res.text
    body = res.text
    for key in ("antibody", "lot", "unit", "ticket", "recipe"):
        assert str(other_lab[key]) not in body


def test_lab_id_in_request_is_ignored(client, headers, other_lab):
    res = client.get(f"/api/antibodies/?lab_id={other_lab['lab'].id}", headers=headers)
    assert res.status_code in (200, 403)
    assert str(other_lab["antibody"]) not in res.text


def test_token_with_forged_lab_id_is_rejected(client, admin_user, other_lab):
    token = create_access_token({
        "sub": str(admin_user.id),
        "lab_id": str(other_lab["lab"].id),
        "role": admin_user.role.value,
    })
    res = client.get("/api/antibodies/", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    assert str(other_lab["antibody"]) not in res.text


def test_own_vial_cannot_be_opened_into_other_lab_cell(client, db, lab, headers, other_lab):
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="A-1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)
    db.add_all([antibody, lot, vial])
    db.commit()

    res = client.post(
        f"/api/vials/{vial.id}/open?force=true",
        headers=headers,
        json={"cell_id": str(other_lab["cell"])},
    )

    assert res.status_code in (400, 403, 404), res.text
    db.expire_all()
    assert db.get(Vial, vial.id).status == VialStatus.SEALED
