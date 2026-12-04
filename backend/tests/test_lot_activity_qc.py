"""The Lot Activity report shows each lot's QC status and the note from its latest QC decision."""

import uuid

from app.models.models import Antibody, AuditLog, Lab, Lot, QCStatus, UserRole
from tests.test_orders import _headers, _make_user


def _lot(db, lab, number):
    """Add a reagent and a lot awaiting QC."""
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD19", fluorochrome="PE")
    lot = Lot(id=uuid.uuid4(), lab_id=lab.id, antibody_id=ab.id, lot_number=number, qc_status=QCStatus.PENDING)
    db.add_all([ab, lot])
    db.commit()
    return lot


def _rows(client, user):
    """The Lot Activity report's preview rows keyed by lot number."""
    res = client.get("/api/reports/lot-activity/preview", headers=_headers(user))
    assert res.status_code == 200, res.text
    return {r["lot_number"]: r for r in res.json()["rows"]}


def test_qc_status_and_latest_note(client, db, lab):
    supervisor = _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
    failed = _lot(db, lab, "FAILED")
    approved = _lot(db, lab, "APPROVED")
    _lot(db, lab, "PENDING")
    qc = lambda lot, status, note: client.patch(  # noqa: E731
        f"/api/lots/{lot.id}/qc", headers=_headers(supervisor), json={"qc_status": status, "note": note},
    )
    assert qc(approved, "approved", "Matched prior lot").status_code == 200
    assert qc(failed, "approved", "First look fine").status_code == 200
    assert qc(failed, "failed", "MFI shift 40%").status_code == 200

    rows = _rows(client, supervisor)

    assert (rows["FAILED"]["qc_status"], rows["FAILED"]["qc_note"]) == ("Failed", "MFI shift 40%")
    assert (rows["APPROVED"]["qc_status"], rows["APPROVED"]["qc_note"]) == ("Approved", "Matched prior lot")
    assert (rows["PENDING"]["qc_status"], rows["PENDING"]["qc_note"]) == ("Pending", "")


def test_csv_has_qc_columns(client, db, lab):
    viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
    _lot(db, lab, "L1")

    res = client.get("/api/reports/lot-activity/csv", headers=_headers(viewer))

    assert res.status_code == 200
    assert "QC Doc,QC Status,QC Note,QC Approved" in res.text


def test_other_labs_qc_notes_not_used(client, db, lab):
    """Audit rows are matched by lab as well as lot id."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()

    lot = _lot(db, lab, "MINE")
    outsider = _make_user(db, other, UserRole.SUPERVISOR, "sup@other.com")
    db.add(AuditLog(lab_id=other.id, user_id=outsider.id, action="lot.qc_failed", entity_type="lot",
                    entity_id=lot.id, note="Foreign note"))
    db.commit()
    viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")

    assert _rows(client, viewer)["MINE"]["qc_note"] == ""
