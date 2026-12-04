"""Setting up and editing supplies from a spreadsheet: download, preview, apply."""

import csv
import io
import uuid

from app.models.models import AuditLog, Supply, SupplyBatch, SupplyMovement, UserRole
from tests.test_supplies import _create, _headers, _make_user, other_lab_headers, tech_headers  # noqa: F401

HEADER = "Name,Category,Location,Vendor,Catalog #,Counted by the,Ordered by the,Units per pack,Reorder at,Order quantity,Track lot and expiry,Barcode,Notes,In stock now\n"


def _upload(client, headers, text, apply=False):
    """Upload a supply spreadsheet, as a preview unless `apply` is set."""
    return client.post(
        "/api/supplies/import",
        params={"apply": apply},
        files={"file": ("supplies.csv", text.encode(), "text/csv")},
        headers=headers,
    )


def _supplies(db, lab):
    """A lab's supplies keyed by name."""
    return {s.name: s for s in db.query(Supply).filter(Supply.lab_id == lab.id).all()}


def _on_hand(db, supply):
    """How many units of a supply are on hand across its batches."""
    return sum(b.quantity for b in db.query(SupplyBatch).filter(SupplyBatch.supply_id == supply.id))


# ── Download ───────────────────────────────────────────────────────────────


def test_empty_lab_gets_a_starter_sheet_with_examples(client, auth_headers):
    res = client.get("/api/supplies/export.csv", headers=auth_headers)
    assert res.status_code == 200
    rows = list(csv.reader(io.StringIO(res.text)))
    assert rows[0][0] == "Name" and rows[0][-1] == "In stock now"
    assert rows[1][0] == "Nitrile gloves, M"


def test_download_lists_the_labs_supplies_without_counts(client, db, lab, auth_headers, other_lab_headers):  # noqa: F811
    _create(client, auth_headers, name="=HYPERLINK(\"x\")", location="Room 210")
    _create(client, other_lab_headers, name="Other lab gloves")
    rows = list(csv.DictReader(io.StringIO(client.get("/api/supplies/export.csv", headers=auth_headers).text)))
    assert len(rows) == 1
    assert rows[0]["Name"].startswith("'=")  # formula-safe
    assert (rows[0]["Counted by the"], rows[0]["Ordered by the"], rows[0]["Units per pack"]) == ("box", "case", "10")
    assert rows[0]["In stock now"] == ""


def test_only_supervisors_and_up_can_download_or_import(client, tech_headers):  # noqa: F811
    assert client.get("/api/supplies/export.csv", headers=tech_headers).status_code == 403
    assert _upload(client, tech_headers, HEADER + "Gloves\n").status_code == 403


def test_import_is_refused_when_supplies_are_off(client, db, lab, auth_headers):
    lab.settings = {"supplies_enabled": False}
    db.commit()
    assert _upload(client, auth_headers, HEADER + "Gloves\n").status_code == 403


# ── Preview ────────────────────────────────────────────────────────────────


def test_preview_saves_nothing(client, db, lab, auth_headers):
    res = _upload(client, auth_headers, HEADER + "Kimwipes,Wipes,,,,box,case,60,10,1,no,,,25\n")
    assert res.status_code == 200
    body = res.json()
    assert (body["created"], body["counted"], body["errors"], body["applied"]) == (1, 1, 0, False)
    assert body["rows"][0] == {
        "row": 2, "name": "Kimwipes", "action": "create", "changes": [], "in_stock": 25, "errors": [],
    }
    assert _supplies(db, lab) == {}


def test_preview_reports_each_bad_row(client, auth_headers):
    sheet = HEADER + (
        ",Gloves,,,,box,,,,,,,,\n"  # no name
        "Tips,,,,,box,,ten,,,,,,\n"  # not a number
        "Tubes,,,,,bag,,,,,maybe,,,\n"  # not yes/no
        "Wipes,,,,,box,,12,,,,,,\n"  # pack size without a pack name
        "Tips,,,,,box,,,,,,,,\n"  # duplicate
        "Buffer,,,,,bottle,,,,,yes,,,4\n"  # count for a lot-tracked item
        "Pipettes,,,,,box,,,0,,,,,\n"  # reorder at must be >= 1
    )
    rows = _upload(client, auth_headers, sheet).json()["rows"]
    errors = {r["row"]: " ".join(r["errors"]) for r in rows}
    assert "Name is missing" in errors[2]
    assert "must be a number" in errors[3]
    assert "yes or no" in errors[4]
    assert "Ordered by the" in errors[5]
    assert "Same name as row 3" in errors[6]
    assert "tracks lots" in errors[7]
    assert "Reorder at" in errors[8]


def test_unknown_columns_are_listed_and_common_headings_understood(client, auth_headers):
    sheet = "Item,Cat No,Unit,Par,Qty,Shelf life\nGloves,19-130,box,4,12,1 year\n"
    body = _upload(client, auth_headers, sheet).json()
    assert body["ignored_columns"] == ["Shelf life"]
    assert body["rows"][0]["errors"] == []
    assert body["rows"][0]["in_stock"] == 12


def test_a_sheet_without_a_name_column_is_refused(client, auth_headers):
    res = _upload(client, auth_headers, "Vendor,Catalog\nFisher,1\n")
    assert res.status_code == 422
    assert "Name" in res.json()["detail"]


# ── Apply ──────────────────────────────────────────────────────────────────


def test_apply_creates_supplies_with_starting_stock(client, db, lab, auth_headers):
    sheet = HEADER + "Kimwipes,Wipes,Room 210,Kimberly-Clark,34155,box,case,60,10,1,no,,,25\n"
    res = _upload(client, auth_headers, sheet, apply=True)
    assert res.status_code == 200 and res.json()["applied"] is True
    wipes = _supplies(db, lab)["Kimwipes"]
    assert (wipes.unit_name, wipes.package_name, wipes.units_per_package) == ("box", "case", 60)
    assert (wipes.low_stock_threshold, wipes.reorder_quantity, wipes.location) == (10, 1, "Room 210")
    assert _on_hand(db, wipes) == 25
    move = db.query(SupplyMovement).filter(SupplyMovement.supply_id == wipes.id).one()
    assert move.note == "Entered from a spreadsheet"
    actions = {a.action for a in db.query(AuditLog).filter(AuditLog.entity_id == wipes.id)}
    assert actions == {"supply.created", "supply.counted"}


def test_apply_updates_matching_supplies_and_leaves_blanks_alone(client, db, lab, auth_headers):
    made = _create(client, auth_headers, name="Nitrile gloves, M", location="Room 210", low_stock_threshold=6)
    sheet = HEADER + '"nitrile gloves, m",,Room 212,,,,,,8,,,,,\n'
    preview = _upload(client, auth_headers, sheet).json()["rows"][0]
    assert (preview["action"], preview["changes"]) == ("update", ["Location", "Reorder at"])
    assert _upload(client, auth_headers, sheet, apply=True).status_code == 200
    gloves = db.get(Supply, uuid.UUID(made["id"]))
    assert (gloves.name, gloves.location, gloves.low_stock_threshold, gloves.package_name) == (
        "Nitrile gloves, M", "Room 212", 8, "case",
    )
    assert db.query(AuditLog).filter(AuditLog.entity_id == gloves.id, AuditLog.action == "supply.updated").count() == 1


def test_reuploading_the_download_changes_nothing(client, db, lab, auth_headers):
    _create(client, auth_headers, location="Room 210", low_stock_threshold=6)
    sheet = client.get("/api/supplies/export.csv", headers=auth_headers).text
    body = _upload(client, auth_headers, sheet, apply=True).json()
    assert [r["action"] for r in body["rows"]] == ["unchanged"]
    assert db.query(AuditLog).filter(AuditLog.action == "supply.updated").count() == 0


def test_apply_with_any_bad_row_saves_nothing(client, db, lab, auth_headers):
    sheet = HEADER + "Kimwipes,,,,,box,,,,,,,,\nTips,,,,,box,,ten,,,,,,\n"
    res = _upload(client, auth_headers, sheet, apply=True)
    assert res.status_code == 422
    assert _supplies(db, lab) == {}


def test_import_only_matches_the_users_own_lab(client, db, lab, auth_headers, other_lab_headers):  # noqa: F811
    theirs = _create(client, other_lab_headers, name="Shared name", location="Their room")
    _upload(client, auth_headers, HEADER + "Shared name,,My room,,,,,,,,,,,\n", apply=True)
    assert db.get(Supply, uuid.UUID(theirs["id"])).location == "Their room"
    assert _supplies(db, lab)["Shared name"].location == "My room"


def test_supervisor_can_import(client, db, lab):
    headers = _headers(_make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com"))
    assert _upload(client, headers, HEADER + "Gloves,,,,,box,,,,,,,,\n", apply=True).status_code == 200


def test_excel_windows_encoding_is_read(client, auth_headers):
    sheet = (HEADER + "Pipette tips 10 µL,,,,,box,,,,,,,,\n").encode("cp1252")
    res = client.post("/api/supplies/import", files={"file": ("s.csv", sheet, "text/csv")}, headers=auth_headers)
    assert res.json()["rows"][0]["name"] == "Pipette tips 10 µL"


def test_names_and_locations_that_look_like_formulas_survive_a_round_trip(client, db, lab, auth_headers):
    _create(client, auth_headers, name="+4C buffer", location="-80 Freezer")
    _create(client, auth_headers, name="Nitrile gloves, M", location="-20C box")
    sheet = client.get("/api/supplies/export.csv", headers=auth_headers).text
    assert "'-80 Freezer" in sheet  # still formula-safe on download
    body = _upload(client, auth_headers, sheet, apply=True).json()
    assert [r["action"] for r in body["rows"]] == ["unchanged", "unchanged"]
    supplies = _supplies(db, lab)
    assert set(supplies) == {"+4C buffer", "Nitrile gloves, M"}
    assert supplies["+4C buffer"].location == "-80 Freezer"


def test_a_typed_apostrophe_before_plain_text_is_kept(client, db, lab, auth_headers):
    _upload(client, auth_headers, HEADER + "'Tips,,,,,box,,,,,,,,\n", apply=True)
    assert "'Tips" in _supplies(db, lab)
