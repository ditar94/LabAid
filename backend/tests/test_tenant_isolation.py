"""A user in one lab must not be able to read or change another lab's records."""

import re
import uuid
from datetime import date, timedelta

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    AuthProviderType,
    CocktailLot,
    CocktailLotDocument,
    CocktailRecipe,
    Fluorochrome,
    Lab,
    LabAuthProvider,
    Lot,
    LotDocument,
    LotRequest,
    ReagentOrder,
    ReagentOrderDocument,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    StorageCell,
    StorageUnit,
    Supply,
    SupportTicket,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from tests.test_role_matrix import PUBLIC, ROLE_POLICY, SUPER_ADMIN_ONLY


@pytest.fixture()
def other_lab(db, tmp_path):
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
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Other Fridge", rows=1, cols=2)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)
    stored_cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=1, label="A2")
    stored_vial = Vial(
        id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED,
        location_cell_id=stored_cell.id,
    )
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
    # A real file, so a missing lab filter would serve it instead of 404ing.
    # pytest deletes tmp_path after the test.
    pdf = tmp_path / "other_qc.pdf"
    pdf.write_bytes(b"%PDF-1.4 other lab")
    document = LotDocument(
        id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, user_id=user.id,
        file_path=str(pdf), file_name="qc.pdf",
    )
    deleted_document = LotDocument(
        id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, user_id=user.id,
        file_path=str(pdf), file_name="old.pdf", is_deleted=True,
    )
    cocktail_document = CocktailLotDocument(
        id=uuid.uuid4(), lab_id=lab.id, cocktail_lot_id=cocktail_lot.id, user_id=user.id,
        file_path=str(pdf), file_name="cocktail_qc.pdf",
    )
    deleted_cocktail_document = CocktailLotDocument(
        id=uuid.uuid4(), lab_id=lab.id, cocktail_lot_id=cocktail_lot.id, user_id=user.id,
        file_path=str(pdf), file_name="old_cocktail.pdf", is_deleted=True,
    )
    fluorochrome = Fluorochrome(id=uuid.uuid4(), lab_id=lab.id, name="FITC", color="#00ff00")
    lot_request = LotRequest(
        id=uuid.uuid4(), lab_id=lab.id, user_id=user.id, barcode="0101234", quantity=2,
        proposed_antibody={"target": "CD8"},
    )
    order = ReagentOrder(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, quantity=2, requested_by=user.id,
    )
    received_order = ReagentOrder(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, quantity=2, quantity_received=1,
        status=ReagentOrderStatus.ORDERED, requested_by=user.id,
    )
    receipt = ReagentOrderReceipt(
        id=uuid.uuid4(), order_id=received_order.id, quantity=1, received_by=user.id,
    )
    order_document = ReagentOrderDocument(
        id=uuid.uuid4(), lab_id=lab.id, order_id=order.id, user_id=user.id,
        file_path=str(pdf), file_name="packing_slip.pdf",
    )
    supply = Supply(id=uuid.uuid4(), lab_id=lab.id, name="Other Tips")
    db.add_all([
        lab, user, antibody, lot, unit, cell, vial, ticket, recipe, cocktail_lot,
        document, deleted_document, cocktail_document, deleted_cocktail_document,
        fluorochrome, lot_request, order, received_order, supply, stored_cell, stored_vial,
    ])
    # Receipts and order documents have no relationship to their order, so
    # the order rows must exist before they are inserted.
    db.flush()
    db.add_all([receipt, order_document])
    db.commit()
    return {
        "lab": lab,
        "antibody": antibody.id,
        "lot": lot.id,
        "unit": unit.id,
        "cell": cell.id,
        "document": document.id,
        "deleted_document": deleted_document.id,
        "vial": vial.id,
        "ticket": ticket.id,
        "recipe": recipe.id,
        "cocktail_lot": cocktail_lot.id,
        "cocktail_document": cocktail_document.id,
        "deleted_cocktail_document": deleted_cocktail_document.id,
        "fluorochrome": fluorochrome.id,
        "lot_request": lot_request.id,
        "order": order.id,
        "received_order": received_order.id,
        "receipt": receipt.id,
        "order_document": order_document.id,
        "supply": supply.id,
        "stored_cell": stored_cell.id,
        "stored_vial": stored_vial.id,
    }


@pytest.fixture()
def headers(db, lab, admin_token):
    """The lab admin's auth headers, with storage turned on so storage routes can be checked too."""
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
    ("PATCH", "/api/cocktails/lots/{cocktail_lot}/qc", {"qc_status": "approved"}, "Cocktail lot not found"),
    ("POST", "/api/cocktails/lots/{cocktail_lot}/renew", {}, "Cocktail lot not found"),
    ("PATCH", "/api/cocktails/lots/{cocktail_lot}/archive", None, "Cocktail lot not found"),
    ("POST", "/api/cocktails/lots/{cocktail_lot}/store", {"cell_id": "{cell}"}, "Cocktail lot not found"),
    ("POST", "/api/cocktails/lots/{cocktail_lot}/unstore", None, "Cocktail lot not found"),
    ("GET", "/api/cocktail-documents/{cocktail_document}", None, "Document not found"),
    ("PATCH", "/api/cocktail-documents/{cocktail_document}", {"description": "Hijacked"}, "Document not found"),
    ("DELETE", "/api/cocktail-documents/{cocktail_document}", None, "Document not found"),
    ("POST", "/api/cocktail-documents/{deleted_cocktail_document}/restore", None, "Deleted document not found"),
    ("POST", "/api/lots/{lot}/deplete-all-lot", None, "Lot not found"),
    ("POST", "/api/vials/{vial}/return-to-storage", {"cell_id": "{cell}"}, "Vial not found"),
    ("POST", "/api/vials/{vial}/correct/revert-open", {"note": "Hijacked"}, "Vial not found"),
    ("POST", "/api/vials/{vial}/correct/revert-deplete", {"note": "Hijacked"}, "Vial not found"),
    ("POST", "/api/vials/bulk-deplete", {"vial_ids": ["{stored_vial}"]}, "One or more vials not found"),
    ("POST", "/api/vials/move", {"vial_ids": ["{vial}"], "target_unit_id": "{unit}"}, "Target storage unit not found"),
    ("GET", "/api/storage/units/{unit}/next-empty", None, "Storage unit not found"),
    ("POST", "/api/storage/units/{unit}/stock", {"barcode": "Hijacked"}, "Storage unit not found"),
    ("PATCH", "/api/fluorochromes/{fluorochrome}", {"color": "#000000"}, "Fluorochrome not found"),
    ("DELETE", "/api/fluorochromes/{fluorochrome}", None, "Fluorochrome not found"),
    ("PATCH", "/api/lot-requests/{lot_request}/approve", {}, "Lot request not found"),
    ("PATCH", "/api/lot-requests/{lot_request}/reject", {"rejection_note": "Hijacked"}, "Lot request not found"),
    ("PATCH", "/api/orders/{order}", {"quantity": 9}, "Order not found"),
    ("POST", "/api/orders/{order}/approve", None, "Order not found"),
    ("POST", "/api/orders/{order}/reject", {"rejection_note": "Hijacked"}, "Order not found"),
    ("POST", "/api/orders/{order}/order", {}, "Order not found"),
    ("POST", "/api/orders/{order}/cancel", {}, "Order not found"),
    ("POST", "/api/orders/{received_order}/backorder", {"expected_date": "2030-01-01"}, "Order not found"),
    ("POST", "/api/orders/{received_order}/receive", {"lot_id": "{lot}", "quantity": 1}, "Order not found"),
    ("POST", "/api/orders/{received_order}/deliveries", {"quantity": 1}, "Order not found"),
    ("DELETE", "/api/orders/{received_order}/receipts/{receipt}", None, "Order not found"),
    ("GET", "/api/orders/{order}/documents", None, "Order not found"),
    ("GET", "/api/orders/documents/{order_document}", None, "Document not found"),
    ("DELETE", "/api/orders/documents/{order_document}", None, "Document not found"),
    ("GET", "/api/supplies/{supply}", None, "Supply not found"),
    ("GET", "/api/supplies/{supply}/movements", None, "Supply not found"),
    ("PATCH", "/api/supplies/{supply}", {"name": "Hijacked"}, "Supply not found"),
    ("POST", "/api/supplies/{supply}/archive", None, "Supply not found"),
    ("POST", "/api/supplies/{supply}/restore", None, "Supply not found"),
    ("POST", "/api/supplies/{supply}/receive", {"quantity": 1}, "Supply not found"),
    ("POST", "/api/supplies/{supply}/use", {"quantity": 1}, "Supply not found"),
    ("POST", "/api/supplies/{supply}/discard", {"batch_id": "{supply}", "reason": "Hijacked"}, "Supply not found"),
]


@pytest.mark.parametrize("method,path,body,detail", CROSS_LAB_REQUESTS)
def test_cannot_access_other_lab_records(client, headers, other_lab, method, path, body, detail):
    ids = {k: v for k, v in other_lab.items() if k != "lab"}
    url = path.format(**ids)
    res = client.request(method, url, headers=headers, json=_fill(body, ids))
    assert res.status_code == 404, f"{method} {url} returned {res.status_code}: {res.text}"
    assert res.json()["detail"] == detail


@pytest.mark.parametrize(
    "path,detail",
    [
        ("/api/documents/lots/{lot}", "Lot not found"),
        ("/api/cocktail-documents/lots/{cocktail_lot}", "Cocktail lot not found"),
        ("/api/orders/{order}/documents", "Order not found"),
    ],
)
def test_cannot_upload_document_to_other_lab_record(client, headers, other_lab, path, detail):
    res = client.post(
        path.format(**other_lab),
        headers=headers,
        files={"file": ("qc.pdf", b"%PDF-1.4 test", "application/pdf")},
    )
    assert res.status_code == 404, res.text
    assert res.json()["detail"] == detail


def _fill(body, ids):
    """Replace {placeholders} in body values, including inside lists of ids."""
    def fill(value):
        if isinstance(value, str):
            return value.format(**ids)
        if isinstance(value, list):
            return [fill(item) for item in value]
        return value

    if body is None:
        return None
    return {k: fill(v) for k, v in body.items()}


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
    assert db.get(Vial, ids["stored_vial"]).status == VialStatus.SEALED
    assert not db.get(CocktailLotDocument, ids["cocktail_document"]).is_deleted
    assert db.get(CocktailLotDocument, ids["deleted_cocktail_document"]).is_deleted
    assert db.get(Fluorochrome, ids["fluorochrome"]).color == "#00ff00"
    assert db.get(LotRequest, ids["lot_request"]).status.value == "pending"
    order = db.get(ReagentOrder, ids["order"])
    assert (order.status, order.quantity) == (ReagentOrderStatus.REQUESTED, 2)
    assert db.get(ReagentOrder, ids["received_order"]).quantity_received == 1
    assert db.get(ReagentOrderReceipt, ids["receipt"]) is not None
    assert not db.get(ReagentOrderDocument, ids["order_document"]).is_deleted
    supply = db.get(Supply, ids["supply"])
    assert (supply.name, supply.is_active) == ("Other Tips", True)
    assert db.get(CocktailLot, ids["cocktail_lot"]).qc_status.value == "pending"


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


def test_cannot_restore_other_lab_deleted_document(client, db, headers, other_lab):
    res = client.post(f"/api/documents/{other_lab['deleted_document']}/restore", headers=headers)

    assert res.status_code == 404, res.text
    assert res.json()["detail"] == "Deleted document not found"
    db.expire_all()
    assert db.get(LotDocument, other_lab["deleted_document"]).is_deleted is True


def test_cannot_open_other_lab_vials_by_cell(client, db, headers, other_lab):
    res = client.post("/api/vials/bulk-open", headers=headers, json={"cell_ids": [str(other_lab["stored_cell"])]})

    assert res.status_code == 400, res.text
    db.expire_all()
    assert db.get(Vial, other_lab["stored_vial"]).status == VialStatus.SEALED


@pytest.mark.parametrize(
    "path,key",
    [
        ("/api/orders/", "order"),
        ("/api/supplies/", "supply"),
        ("/api/lot-requests/", "lot_request"),
        ("/api/fluorochromes/", "fluorochrome"),
        ("/api/cocktails/lots", "cocktail_lot"),
        ("/api/cocktail-documents/lots/{cocktail_lot}", "cocktail_document"),
    ],
)
def test_other_lab_records_stay_out_of_lists(client, headers, other_lab, path, key):
    res = client.get(path.format(**other_lab), headers=headers)
    assert res.status_code == 200, res.text
    assert str(other_lab[key]) not in res.text


@pytest.mark.parametrize("path", ["/api/orders/pending-count", "/api/lot-requests/pending-count"])
def test_pending_counts_ignore_other_lab(client, headers, other_lab, path):
    res = client.get(path, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["count"] == 0


def test_cannot_change_other_lab_sign_in_provider(client, db, headers, other_lab):
    provider = LabAuthProvider(
        id=uuid.uuid4(), lab_id=other_lab["lab"].id, provider_type=AuthProviderType.PASSWORD, config={},
    )
    db.add(provider)
    db.commit()

    res = client.patch(f"/api/auth/providers/{provider.id}", headers=headers, json={"is_enabled": False})

    assert res.status_code == 403, res.text
    db.refresh(provider)
    assert provider.is_enabled


# Lab-scoped routes that take a record id but are checked somewhere other
# than CROSS_LAB_REQUESTS, and where.
CHECKED_ELSEWHERE = {
    ("POST", "/api/auth/users/{}/reset-password"): "test_user_admin_roles.py",
    ("PATCH", "/api/auth/users/{}/role"): "test_user_admin_roles.py",
    ("PATCH", "/api/auth/users/{}"): "test_user_admin_roles.py",
    ("PATCH", "/api/labs/{}/settings"): "test_user_admin_roles.py",
    ("PATCH", "/api/labs/{}/name"): "test_lab_rename.py",
    ("GET", "/api/auth/providers/{}"): "test_auth_providers.py",
    ("PATCH", "/api/auth/providers/{}"): "test_cannot_change_other_lab_sign_in_provider",
    ("POST", "/api/documents/lots/{}"): "test_cannot_upload_document_to_other_lab_record",
    ("POST", "/api/cocktail-documents/lots/{}"): "test_cannot_upload_document_to_other_lab_record",
    ("POST", "/api/orders/{}/documents"): "test_cannot_upload_document_to_other_lab_record",
    ("GET", "/api/documents/lots/{}"): "test_lot_documents_list_excludes_other_lab",
    ("GET", "/api/cocktail-documents/lots/{}"): "test_other_lab_records_stay_out_of_lists",
    ("POST", "/api/documents/{}/restore"): "test_cannot_restore_other_lab_deleted_document",
}


def _shape(path):
    """A route path with its parameter names blanked, so paths compare regardless of how a
    parameter is named.
    """
    return re.sub(r"\{[^}]+\}", "{}", path)


def test_every_record_route_is_checked_across_labs():
    """A new route that takes a record id must get a cross-lab check.

    Super admin routes are left out: they work across labs on purpose.
    """
    covered = {(method, _shape(path)) for method, path, _, _ in CROSS_LAB_REQUESTS} | CHECKED_ELSEWHERE.keys()
    unchecked = sorted(
        (method, path)
        for (method, path), policy in ROLE_POLICY.items()
        if "{" in path
        and policy not in (PUBLIC, SUPER_ADMIN_ONLY)
        and (method, _shape(path)) not in covered
    )
    assert not unchecked, f"Add a cross-lab check (CROSS_LAB_REQUESTS) for: {unchecked}"
