"""Full lab data export: the zip of every record and uploaded document a lab admin can download."""

import csv
import io
import tempfile
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    AuditLog,
    CocktailLot,
    CocktailLotDocument,
    CocktailRecipe,
    Lab,
    Lot,
    LotDocument,
    ReagentComponent,
    ReagentOrder,
    ReagentOrderDocument,
    ReagentOrderStatus,
    StorageCell,
    StorageUnit,
    SupportTicket,
    TicketReply,
    User,
    UserRole,
    Vial,
    VialStatus,
)


def _headers(user, lab_id=None, impersonating=False):
    """Bearer headers for a user, optionally as the super admin supporting (impersonating) another lab."""
    claims = {"sub": str(user.id), "lab_id": str(lab_id or user.lab_id), "role": user.role.value}
    if impersonating:
        claims["impersonating"] = True
    return {"Authorization": f"Bearer {create_access_token(claims)}"}


def _user(db, lab, role, email, name):
    """Add a user with a pending invite token, so the export can be checked to leave secrets out."""
    user = User(
        id=uuid.uuid4(), lab_id=lab.id, email=email, hashed_password=hash_password("password123"),
        full_name=name, role=role, is_active=True, must_change_password=False,
        invite_token="secret-invite-token",
    )
    db.add(user)
    db.commit()
    return user


def _stored_file(tmp_path, name, content):
    """A document on local disk, as uploads are stored when object storage is off."""
    path = tmp_path / "uploads" / f"{uuid.uuid4()}-{name}"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(content)
    return str(path.relative_to(tmp_path))


def _seed_lab(db, tmp_path, lab, user, tag):
    """One of each exported record, with names carrying ``tag`` so labs can be told apart."""
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target=f"CD3{tag}", fluorochrome="FITC")
    component = ReagentComponent(id=uuid.uuid4(), antibody_id=antibody.id, target=f"COMP{tag}", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number=f"LOT{tag}")
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name=f"Box{tag}", rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label=f"CELL{tag}")
    vial = Vial(
        id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.OPENED,
        opened_at=datetime(2026, 11, 2, 14, 30, tzinfo=timezone.utc), opened_by=user.id,
    )
    recipe = CocktailRecipe(id=uuid.uuid4(), lab_id=lab.id, name=f"Panel{tag}", shelf_life_days=7)
    cocktail_lot = CocktailLot(
        id=uuid.uuid4(), lab_id=lab.id, recipe_id=recipe.id, lot_number=f"CLOT{tag}",
        preparation_date=date.today(), expiration_date=date.today() + timedelta(days=7), created_by=user.id,
    )
    order = ReagentOrder(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, quantity=2,
        status=ReagentOrderStatus.RECEIVED, requested_by=user.id,
    )
    docs = [
        LotDocument(
            id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, user_id=user.id, is_qc_document=True,
            file_path=_stored_file(tmp_path, "qc.pdf", f"QC{tag}".encode()), file_name="qc.pdf",
        ),
        CocktailLotDocument(
            id=uuid.uuid4(), lab_id=lab.id, cocktail_lot_id=cocktail_lot.id, user_id=user.id,
            file_path=_stored_file(tmp_path, "cocktail.pdf", f"COCKTAIL{tag}".encode()), file_name="cocktail.pdf",
        ),
        ReagentOrderDocument(
            id=uuid.uuid4(), lab_id=lab.id, order_id=order.id, user_id=user.id, doc_type="packing_slip",
            file_path=_stored_file(tmp_path, "slip.pdf", f"SLIP{tag}".encode()), file_name="packing slip.pdf",
        ),
    ]
    ticket = SupportTicket(id=uuid.uuid4(), lab_id=lab.id, user_id=user.id, subject=f"Help{tag}", message="Hi")
    reply = TicketReply(id=uuid.uuid4(), ticket_id=ticket.id, user_id=user.id, message=f"REPLY{tag}")
    # No relationships link these objects, so add parents first for the foreign keys.
    for batch in ([antibody, unit, recipe, ticket], [component, lot, cell, cocktail_lot, order, reply], [vial, *docs]):
        db.add_all(batch)
        db.flush()
    db.commit()
    return {"antibody": antibody, "lot": lot, "order": order, "lot_doc": docs[0]}


@pytest.fixture()
def seeded(db, tmp_path, lab, admin_user):
    """The test lab filled with one of every record and document the export covers."""
    return _seed_lab(db, tmp_path, lab, admin_user, "OWN")


@pytest.fixture()
def other_lab(db, tmp_path):
    """A second lab filled the same way, whose data must never appear in this lab's export."""
    lab = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(lab)
    db.commit()
    user = _user(db, lab, UserRole.LAB_ADMIN, "other@test.com", "Other Admin")
    _seed_lab(db, tmp_path, lab, user, "OTHER")
    return lab


def _download(client, headers):
    """Download the lab's data export and open it as a zip file."""
    res = client.get("/api/labs/data-export", headers=headers)
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(res.content))


def _rows(zf, name):
    """Read one CSV from the export as rows of named columns."""
    return list(csv.DictReader(io.StringIO(zf.read(name).decode("utf-8-sig"))))


def test_export_has_every_table_and_document(client, db, auth_headers, seeded):
    zf = _download(client, auth_headers)
    names = set(zf.namelist())

    for expected in (
        "README.txt", "reagents.csv", "reagent_components.csv", "reagent_lots.csv", "vials.csv",
        "supplies.csv", "supply_batches.csv", "supply_movements.csv", "orders.csv", "order_receipts.csv",
        "lot_requests.csv", "cocktail_recipes.csv", "cocktail_recipe_components.csv", "cocktail_lots.csv",
        "cocktail_lot_sources.csv", "storage_units.csv", "storage_cells.csv", "fluorochromes.csv",
        "users.csv", "audit_log.csv", "reagent_lot_documents.csv", "cocktail_lot_documents.csv",
        "order_documents.csv", "support_tickets.csv", "support_ticket_replies.csv",
    ):
        assert expected in names

    # Files sit in folders named after the reagent lot, cocktail lot and order they belong to.
    assert zf.read("documents/reagent-lots/CD3OWN-FITC - lot LOTOWN/qc.pdf") == b"QCOWN"
    assert zf.read("documents/cocktail-lots/PanelOWN - lot CLOTOWN/cocktail.pdf") == b"COCKTAILOWN"
    order = seeded["order"]
    order_folder = f"documents/orders/{order.created_at:%Y-%m-%d} CD3OWN-FITC ({str(order.id)[:8]})"
    assert zf.read(f"{order_folder}/packing slip.pdf") == b"SLIPOWN"

    index = _rows(zf, "reagent_lot_documents.csv")
    assert index[0]["file_in_export"] == "documents/reagent-lots/CD3OWN-FITC - lot LOTOWN/qc.pdf"
    assert index[0]["lot_id (name)"] == "LOTOWN"
    assert index[0]["user_id (name)"] == "Test Admin"
    assert index[0]["is_qc_document"] == "yes"
    assert _rows(zf, "order_documents.csv")[0]["doc_type"] == "packing_slip"

    vial = _rows(zf, "vials.csv")[0]
    assert vial["opened_at"] == "2026-11-02 14:30:00"
    assert vial["opened_by (name)"] == "Test Admin"
    assert vial["lot_id (name)"] == "LOTOWN"


def test_export_leaves_out_other_labs(client, auth_headers, seeded, other_lab):
    zf = _download(client, auth_headers)
    for name in zf.namelist():
        assert b"OTHER" not in zf.read(name), name
    # Child tables are scoped through their parent, so these must hold only this lab's rows.
    assert [r["target"] for r in _rows(zf, "reagent_components.csv")] == ["COMPOWN"]
    assert [r["label"] for r in _rows(zf, "storage_cells.csv")] == ["CELLOWN"]
    assert [r["subject"] for r in _rows(zf, "support_tickets.csv")] == ["HelpOWN"]
    assert [r["message"] for r in _rows(zf, "support_ticket_replies.csv")] == ["REPLYOWN"]


def test_export_hides_passwords_and_tokens(client, auth_headers, seeded):
    zf = _download(client, auth_headers)
    users = _rows(zf, "users.csv")
    assert [u["email"] for u in users] == ["admin@test.com"]
    raw = zf.read("users.csv").decode("utf-8-sig")
    assert "hashed_password" not in raw and "invite_token" not in raw
    assert "$2b$" not in raw


def test_export_cells_cannot_run_as_formulas(client, db, auth_headers, seeded):
    seeded["antibody"].clone = '=HYPERLINK("http://evil")'
    db.commit()
    zf = _download(client, auth_headers)
    assert _rows(zf, "reagents.csv")[0]["clone"] == '\'=HYPERLINK("http://evil")'


def test_deleted_document_is_listed_but_not_copied(client, db, auth_headers, seeded):
    seeded["lot_doc"].is_deleted = True
    db.commit()
    zf = _download(client, auth_headers)
    assert not any(n.startswith("documents/reagent-lots/") for n in zf.namelist())
    row = _rows(zf, "reagent_lot_documents.csv")[0]
    assert row["is_deleted"] == "yes"
    assert row["file_in_export"] == ""


def test_missing_stored_file_is_noted(client, db, auth_headers, seeded):
    seeded["lot_doc"].file_path = "uploads/gone.pdf"
    db.commit()
    zf = _download(client, auth_headers)
    assert _rows(zf, "reagent_lot_documents.csv")[0]["file_in_export"].startswith("missing")


def test_same_named_files_do_not_overwrite_each_other(client, db, tmp_path, auth_headers, seeded, admin_user):
    lot = seeded["lot"]
    db.add(LotDocument(
        id=uuid.uuid4(), lab_id=lot.lab_id, lot_id=lot.id, user_id=admin_user.id,
        file_path=_stored_file(tmp_path, "qc.pdf", b"SECOND"), file_name="qc.pdf",
    ))
    db.commit()
    zf = _download(client, auth_headers)
    folder = "documents/reagent-lots/CD3OWN-FITC - lot LOTOWN"
    assert {zf.read(f"{folder}/qc.pdf"), zf.read(f"{folder}/qc (2).pdf")} == {b"QCOWN", b"SECOND"}


def test_document_names_cannot_escape_their_folder(client, db, auth_headers, seeded):
    seeded["lot_doc"].file_name = "../../../etc/passwd"
    seeded["lot"].lot_number = "../x"
    db.commit()
    zf = _download(client, auth_headers)
    doc_paths = [n for n in zf.namelist() if n.startswith("documents/")]
    assert len(doc_paths) == 3
    assert all(part not in ("", ".", "..") for n in doc_paths for part in n.split("/"))


def test_export_is_recorded_in_audit_log(client, db, auth_headers, seeded, admin_user):
    _download(client, auth_headers)
    entry = db.query(AuditLog).filter(AuditLog.action == "lab.data_exported").one()
    assert entry.user_id == admin_user.id
    assert entry.lab_id == admin_user.lab_id
    assert entry.is_support_action is False
    assert '"reagent_lot_documents.csv": 1' in entry.after_state


def test_support_export_is_marked_as_support(client, db, super_admin, seeded, lab):
    _download(client, _headers(super_admin, lab.id, impersonating=True))
    entry = db.query(AuditLog).filter(AuditLog.action == "lab.data_exported").one()
    assert entry.lab_id == lab.id
    assert entry.is_support_action is True


def test_temporary_zip_is_removed(client, auth_headers, seeded, tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    _download(client, auth_headers)
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("role", [UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY])
def test_non_admins_cannot_export(client, db, lab, seeded, role):
    user = _user(db, lab, role, f"{role.value}@test.com", "Bench Tech")
    res = client.get("/api/labs/data-export", headers=_headers(user))
    assert res.status_code == 403


def test_super_admin_without_a_lab_gets_a_clear_error(client, super_token):
    res = client.get("/api/labs/data-export", headers={"Authorization": f"Bearer {super_token}"})
    assert res.status_code == 400
