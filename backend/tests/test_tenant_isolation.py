"""A user in one lab must not be able to read or change another lab's records."""

import os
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
    # A real file, so a missing lab filter would serve it instead of 404ing.
    os.makedirs("other", exist_ok=True)
    with open("other/qc.pdf", "wb") as f:
        f.write(b"%PDF-1.4 other lab")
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


# (method, path, json body, expected 404 detail). Path and body placeholders
# are filled with the other lab's record ids.
CROSS_LAB_REQUESTS = [
    ("GET", "/api/antibodies/{antibody}", None, "Antibody not found"),
    ("PATCH", "/api/antibodies/{antibody}", {"target": "Hijacked"}, "Antibody not found"),
    ("PATCH", "/api/antibodies/{antibody}/archive", None, "Antibody not found"),
    ("POST", "/api/lots/", {"antibody_id": "{antibody}", "lot_number": "Hijacked"}, "Antibody not found"),
    ("GET", "/api/lots/{lot}", None, "Lot not found"),
    ("PATCH", "/api/lots/{lot}", {"lot_number": "Hijacked"}, "Lot not found"),
    ("PATCH", "/api/lots/{lot}/qc", {"qc_status": "approved"}, "Lot not found"),
    ("PATCH", "/api/lots/{lot}/archive", None, "Lot not found"),
    ("POST", "/api/lots/{lot}/deplete-all", None, "Lot not found"),
    ("POST", "/api/vials/{vial}/open", {"cell_id": "{cell}"}, "Vial not found"),
    ("POST", "/api/vials/{vial}/deplete", None, "Vial not found"),
    ("GET", "/api/storage/units/{unit}/grid", None, "Storage unit not found"),
    ("GET", "/api/storage/units/{unit}/available-slots", None, "Storage unit not found"),
    ("DELETE", "/api/storage/units/{unit}", None, "Storage unit not found"),
    ("GET", "/api/documents/{document}", None, "Document not found"),
    ("PATCH", "/api/documents/{document}", {"description": "Hijacked"}, "Document not found"),
    ("DELETE", "/api/documents/{document}", None, "Document not found"),
    ("GET", "/api/tickets/{ticket}", None, "Ticket not found"),
    ("POST", "/api/tickets/{ticket}/replies", {"message": "Hijacked"}, "Ticket not found"),
    ("PATCH", "/api/tickets/{ticket}/status", {"status": "open"}, "Ticket not found"),
    ("GET", "/api/cocktails/recipes/{recipe}", None, "Recipe not found"),
    ("PATCH", "/api/cocktails/recipes/{recipe}", {"name": "Hijacked"}, "Recipe not found"),
    ("GET", "/api/cocktails/lots/{cocktail_lot}", None, "Cocktail lot not found"),
    ("POST", "/api/cocktails/lots/{cocktail_lot}/deplete", None, "Cocktail lot not found"),
]


@pytest.mark.parametrize("method,path,body,detail", CROSS_LAB_REQUESTS)
def test_cannot_access_other_lab_records(client, headers, other_lab, method, path, body, detail):
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    url = path.format(**ids)
    res = client.request(method, url, headers=headers, json=_fill(body, ids))
    assert res.status_code == 404, f"{method} {url} returned {res.status_code}: {res.text}"
    assert res.json()["detail"] == detail


def test_cannot_upload_document_to_other_lab_lot(client, headers, other_lab):
    res = client.post(
        f"/api/documents/lots/{other_lab['lot']}",
        headers=headers,
        files={"file": ("qc.pdf", b"%PDF-1.4 test", "application/pdf")},
    )
    assert res.status_code == 404, res.text
    assert res.json()["detail"] == "Lot not found"


def _fill(body, ids):
    if body is None:
        return None
    return {k: v.format(**ids) if isinstance(v, str) else v for k, v in body.items()}


def test_other_lab_records_unchanged(client, db, headers, other_lab):
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    for method, path, body, _ in CROSS_LAB_REQUESTS:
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


@pytest.fixture()
def own_lab(db, lab, admin_user):
    """One record of each listed type in the signed-in admin's own lab."""
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number="A-1")
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Own Fridge", rows=1, cols=1)
    ticket = SupportTicket(
        id=uuid.uuid4(), lab_id=lab.id, user_id=admin_user.id, subject="Own", message="Own"
    )
    recipe = CocktailRecipe(id=uuid.uuid4(), lab_id=lab.id, name="Own Panel", shelf_life_days=7)
    db.add_all([antibody, lot, unit, ticket, recipe])
    db.commit()
    return {"antibody": antibody.id, "lot": lot.id, "unit": unit.id, "ticket": ticket.id, "recipe": recipe.id}


@pytest.mark.parametrize(
    "path,key",
    [
        ("/api/antibodies/", "antibody"),
        ("/api/lots/", "lot"),
        ("/api/storage/units", "unit"),
        ("/api/tickets/", "ticket"),
        ("/api/cocktails/recipes", "recipe"),
    ],
)
def test_lists_show_own_lab_only(client, headers, own_lab, other_lab, path, key):
    res = client.get(path, headers=headers)
    assert res.status_code == 200, res.text
    assert str(own_lab[key]) in res.text
    for other_key in ("antibody", "lot", "unit", "ticket", "recipe"):
        assert str(other_lab[other_key]) not in res.text


def test_impersonation_flag_ignored_for_non_super_admin(client, admin_user, other_lab):
    token = create_access_token({
        "sub": str(admin_user.id),
        "lab_id": str(other_lab["lab"].id),
        "role": admin_user.role.value,
        "impersonating": True,
    })
    res = client.get(
        f"/api/antibodies/{other_lab['antibody']}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 404, res.text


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


def test_super_admin_impersonation_scopes_to_target_lab(client, super_admin, other_lab):
    token = create_access_token({
        "sub": str(super_admin.id),
        "lab_id": str(other_lab["lab"].id),
        "role": super_admin.role.value,
        "impersonating": True,
    })
    res = client.get("/api/antibodies/", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200, res.text
    assert str(other_lab["antibody"]) in res.text
