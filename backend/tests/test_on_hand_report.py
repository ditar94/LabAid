"""On-hand inventory report: what is on the shelf now, by lot, with expiry, QC status and location."""

import uuid
from datetime import date, timedelta

import pytest

from app.models.models import (
    Antibody,
    Lab,
    Lot,
    QCStatus,
    StorageCell,
    StorageUnit,
    UserRole,
    Vial,
    VialStatus,
)
from tests.test_orders import _headers, _make_user

TODAY = date.today()


@pytest.fixture()
def viewer(db, lab):
    """A read-only user in the test lab, who can run reports."""
    return _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")


class _Shelf:
    """Builds lots and vials for one lab, with sealed vials placed in a fridge."""

    def __init__(self, db, lab, unit_name="Fridge"):
        self.db, self.lab = db, lab
        self.unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name=unit_name, rows=4, cols=4)
        db.add(self.unit)
        self.next_cell = 0

    def antibody(self, target="CD3"):
        """Add a reagent to the shelf's lab."""
        ab = Antibody(id=uuid.uuid4(), lab_id=self.lab.id, target=target, fluorochrome="PE")
        self.db.add(ab)
        return ab

    def lot(self, ab, number, *, expires=None, qc=QCStatus.APPROVED, sealed=0, opened=0, depleted=0, archived=False):
        """Add a lot with the given expiry, QC status and vial counts by status; sealed
        vials go into the fridge.
        """
        lot = Lot(
            id=uuid.uuid4(), lab_id=self.lab.id, antibody_id=ab.id, lot_number=number,
            expiration_date=expires, qc_status=qc, is_archived=archived,
        )
        self.db.add(lot)
        for _ in range(sealed):
            r, c = divmod(self.next_cell, 4)
            self.next_cell += 1
            cell = StorageCell(id=uuid.uuid4(), storage_unit_id=self.unit.id, row=r, col=c, label=f"{chr(65 + r)}{c + 1}")
            self.db.add_all([cell, Vial(id=uuid.uuid4(), lab_id=self.lab.id, lot_id=lot.id,
                                        status=VialStatus.SEALED, location_cell_id=cell.id)])
        for status, n in ((VialStatus.OPENED, opened), (VialStatus.DEPLETED, depleted)):
            self.db.add_all(Vial(id=uuid.uuid4(), lab_id=self.lab.id, lot_id=lot.id, status=status) for _ in range(n))
        self.db.commit()
        return lot


def _preview(client, user, **params):
    """The On Hand report's preview rows for the given filters."""
    res = client.get("/api/reports/on-hand/preview", headers=_headers(user), params=params)
    assert res.status_code == 200, res.text
    return res.json()["rows"]


def test_rows_show_stock_status_and_location(client, db, lab, viewer):
    shelf = _Shelf(db, lab)
    ab = shelf.antibody()
    shelf.lot(ab, "NEW", expires=TODAY + timedelta(days=300), sealed=1)
    shelf.lot(ab, "SOON", expires=TODAY + timedelta(days=10), sealed=2, opened=1)
    shelf.lot(ab, "NODATE", sealed=1)
    shelf.lot(ab, "EXPIRED", expires=TODAY - timedelta(days=3), sealed=1)
    shelf.lot(ab, "FAILED", expires=TODAY + timedelta(days=50), qc=QCStatus.FAILED, sealed=1)
    shelf.lot(ab, "PENDING", expires=TODAY + timedelta(days=200), qc=QCStatus.PENDING, sealed=1)
    shelf.lot(ab, "ARCHIVED", expires=TODAY + timedelta(days=100), sealed=1, archived=True)
    shelf.lot(ab, "USED-UP", expires=TODAY + timedelta(days=20), depleted=3)

    rows = {r["lot_number"]: r for r in _preview(client, viewer)}

    assert "USED-UP" not in rows
    assert [r["lot_number"] for r in _preview(client, viewer)] == [
        "EXPIRED", "SOON", "FAILED", "ARCHIVED", "PENDING", "NEW", "NODATE",
    ]
    soon = rows["SOON"]
    assert (soon["sealed"], soon["opened"], soon["days_to_expiry"]) == (2, 1, 10)
    assert soon["location"] == "Fridge: A2, A3"
    assert {k: rows[k]["status"] for k in rows} == {
        "NEW": "Usable", "SOON": "Usable", "NODATE": "Usable", "EXPIRED": "Expired",
        "FAILED": "Failed QC", "PENDING": "Pending QC", "ARCHIVED": "Archived",
    }
    assert rows["PENDING"]["qc_status"] == "Pending"
    assert rows["NODATE"]["days_to_expiry"] == ""


def test_other_labs_stock_is_excluded(client, db, lab, viewer):
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    mine, theirs = _Shelf(db, lab), _Shelf(db, other, unit_name="Their Fridge")
    mine.lot(mine.antibody(), "MINE", expires=TODAY + timedelta(days=30), sealed=1)
    their_ab = theirs.antibody()
    theirs.lot(their_ab, "THEIRS", expires=TODAY + timedelta(days=30), sealed=1)

    assert [r["lot_number"] for r in _preview(client, viewer)] == ["MINE"]
    assert _preview(client, viewer, antibody_id=str(their_ab.id)) == []


def test_antibody_filter(client, db, lab, viewer):
    shelf = _Shelf(db, lab)
    cd3, cd4 = shelf.antibody("CD3"), shelf.antibody("CD4")
    shelf.lot(cd3, "L3", expires=TODAY + timedelta(days=30), sealed=1)
    shelf.lot(cd4, "L4", expires=TODAY + timedelta(days=30), sealed=1)

    assert [r["lot_number"] for r in _preview(client, viewer, antibody_id=str(cd4.id))] == ["L4"]


def test_csv_escapes_formulas_and_has_header(client, db, lab, viewer):
    shelf = _Shelf(db, lab)
    shelf.lot(shelf.antibody(), "=HYPERLINK(\"x\")", expires=TODAY + timedelta(days=30), sealed=1)

    res = client.get("/api/reports/on-hand/csv", headers=_headers(viewer))

    assert res.status_code == 200
    assert "OnHandInventory_AllAntibodies_" in res.headers["content-disposition"]
    text = res.text
    assert text.startswith("Report,On-Hand Reagents")
    assert "'=HYPERLINK" in text
    assert "Antibody,Lot #,Expiration,Days to Expiry,QC Status,Status,Sealed,Opened,Location" in text


def test_pdf_downloads(client, db, lab, viewer):
    shelf = _Shelf(db, lab)
    shelf.lot(shelf.antibody(), "L1", expires=TODAY + timedelta(days=30), sealed=2)

    res = client.get("/api/reports/on-hand/pdf", headers=_headers(viewer))

    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF")


def test_other_labs_names_stay_out_of_filenames(client, db, lab, viewer):
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    theirs = _Shelf(db, other)
    their_ab = theirs.antibody("SECRETCD")
    their_lot = theirs.lot(their_ab, "SECRETLOT", expires=TODAY + timedelta(days=30), sealed=1)

    on_hand = client.get("/api/reports/on-hand/csv", headers=_headers(viewer), params={"antibody_id": str(their_ab.id)})
    activity = client.get(
        "/api/reports/lot-activity/csv", headers=_headers(viewer),
        params={"antibody_id": str(their_ab.id), "lot_id": str(their_lot.id)},
    )

    for res in (on_hand, activity):
        assert res.status_code == 200
        assert "SECRET" not in res.headers["content-disposition"]
