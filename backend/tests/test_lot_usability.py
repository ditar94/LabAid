"""Which lots a vial may be opened from, and how a lot fails QC.

A failed lot is never opened. A lot pending QC or past its expiration date
is opened only when the user confirms (``force``), and the audit entry says
which check was overridden. Failing a lot needs a reason.
"""

import uuid
from datetime import date, timedelta

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    StorageCell,
    StorageUnit,
    User,
    UserRole,
    Vial,
    VialStatus,
)


def _headers(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({
        "sub": str(user.id),
        "lab_id": str(user.lab_id),
        "role": user.role.value,
    })
    return {"Authorization": f"Bearer {token}"}


def _make_user(db, lab, role):
    """Add an active user with the given role and a unique email to a lab."""
    user = User(
        id=uuid.uuid4(),
        lab_id=lab.id,
        email=f"{role.value}-{uuid.uuid4().hex[:6]}@test.com",
        hashed_password=hash_password("password123"),
        full_name=role.value.title(),
        role=role,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    return user


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab: can open vials but not set QC."""
    return _make_user(db, lab, UserRole.TECH)


@pytest.fixture()
def supervisor(db, lab):
    """A supervisor in the test lab, who can pass or fail a lot's QC."""
    return _make_user(db, lab, UserRole.SUPERVISOR)


def _sealed_vial(db, lab, *, qc_status=QCStatus.APPROVED, expiration_date=None):
    """Create a lot with one sealed vial in its own storage cell."""
    antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="PE")
    lot = Lot(
        id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id,
        lot_number=f"L-{uuid.uuid4().hex[:6]}", qc_status=qc_status,
        expiration_date=expiration_date,
    )
    unit = StorageUnit(id=uuid.uuid4(), lab_id=lab.id, name="Fridge", rows=1, cols=1)
    cell = StorageCell(id=uuid.uuid4(), storage_unit_id=unit.id, row=0, col=0, label="A1")
    vial = Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED, location_cell_id=cell.id)
    db.add_all([antibody, lot, unit, cell, vial])
    db.commit()
    return vial, cell, lot


def _open(client, user, vial, cell, force=False, reason=None):
    """Open one vial through the API, optionally confirming past a warning with a reason."""
    return client.post(
        f"/api/vials/{vial.id}/open?force={str(force).lower()}",
        headers=_headers(user),
        json={"cell_id": str(cell.id), "qc_override_reason": reason},
    )


def _bulk_open(client, user, cell, force=False, reason=None):
    """Open the vial in one cell through the bulk-open endpoint, which must apply the same checks."""
    return client.post(
        "/api/vials/bulk-open",
        headers=_headers(user),
        json={"cell_ids": [str(cell.id)], "force": force, "qc_override_reason": reason},
    )


def _open_note(db, vial):
    """The note on the vial's open audit row, where overrides are recorded."""
    entry = db.query(AuditLog).filter(AuditLog.action == "vial.opened", AuditLog.entity_id == vial.id).one()
    return entry.note or ""


class TestOpeningFailedLots:
    """A vial from a lot that failed QC can never be opened, even when the user confirms."""
    def test_failed_lot_refused_even_with_force(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, qc_status=QCStatus.FAILED)

        res = _open(client, tech, vial, cell, force=True)

        assert res.status_code == 409
        assert "failed QC" in res.json()["detail"]
        assert res.headers["x-open-check"] == "qc_failed"
        db.expire_all()
        assert db.get(Vial, vial.id).status == VialStatus.SEALED

    def test_failed_lot_refused_in_bulk_open(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, qc_status=QCStatus.FAILED)

        res = _bulk_open(client, tech, cell, force=True)

        assert res.status_code == 409
        db.expire_all()
        assert db.get(Vial, vial.id).status == VialStatus.SEALED


class TestOpeningPendingLots:
    """Opening a vial from a lot still awaiting QC needs a confirmation and a reason."""
    def test_pending_lot_needs_confirmation_and_reason(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        unconfirmed = _open(client, tech, vial, cell)
        assert unconfirmed.status_code == 409
        assert unconfirmed.headers["x-open-check"] == "qc_pending"
        assert _open(client, tech, vial, cell, force=True).status_code == 400
        assert _open(client, tech, vial, cell, force=True, reason="   ").status_code == 400
        db.expire_all()
        assert db.get(Vial, vial.id).status == VialStatus.SEALED

        res = _open(client, tech, vial, cell, force=True, reason=" Lot-to-lot comparison run ")
        assert res.status_code == 200, res.text
        assert "QC override: lot status was 'pending'; reason: Lot-to-lot comparison run" in _open_note(db, vial)

    def test_pending_lot_needs_reason_in_bulk_open(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        assert _bulk_open(client, tech, cell, force=True).status_code == 400

        res = _bulk_open(client, tech, cell, force=True, reason="Titration")
        assert res.status_code == 200, res.text
        assert "reason: Titration" in _open_note(db, vial)


class TestOpeningExpiredLots:
    """Opening a vial from an expired lot needs a confirmation; a lot expiring today is still usable."""
    def test_expired_lot_needs_confirmation(self, client, db, lab, tech):
        expired_on = date.today() - timedelta(days=1)
        vial, cell, _ = _sealed_vial(db, lab, expiration_date=expired_on)

        res = _open(client, tech, vial, cell)
        assert res.status_code == 409
        assert "expired" in res.json()["detail"]
        assert res.headers["x-open-check"] == "expired"

        res = _open(client, tech, vial, cell, force=True)
        assert res.status_code == 200, res.text
        assert f"Expired lot override: lot expired {expired_on.isoformat()}" in _open_note(db, vial)

    def test_expired_lot_needs_confirmation_in_bulk_open(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, expiration_date=date.today() - timedelta(days=1))

        assert _bulk_open(client, tech, cell).status_code == 409

        res = _bulk_open(client, tech, cell, force=True)
        assert res.status_code == 200, res.text
        assert "Expired lot override" in _open_note(db, vial)

    def test_lot_expiring_today_opens_without_confirmation(self, client, db, lab, tech):
        vial, cell, _ = _sealed_vial(db, lab, expiration_date=date.today())

        res = _open(client, tech, vial, cell)

        assert res.status_code == 200, res.text
        assert _open_note(db, vial) == ""


class TestFailingQC:
    """Failing a lot's QC needs a reason, which is kept in the audit log, and only
    supervisors in that lab can do it.
    """
    def _set_qc(self, client, user, lot, status, note=None):
        """Set a lot's QC status through the API, with an optional note."""
        return client.patch(
            f"/api/lots/{lot.id}/qc",
            headers=_headers(user),
            json={"qc_status": status, "note": note},
        )

    def test_fail_requires_reason(self, client, db, lab, supervisor):
        _, _, lot = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        assert self._set_qc(client, supervisor, lot, "failed").status_code == 400
        assert self._set_qc(client, supervisor, lot, "failed", "   ").status_code == 400
        db.expire_all()
        assert db.get(Lot, lot.id).qc_status == QCStatus.PENDING

    def test_fail_records_reason_in_audit(self, client, db, lab, supervisor):
        _, _, lot = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        res = self._set_qc(client, supervisor, lot, "failed", "  MFI shift 40%  ")

        assert res.status_code == 200, res.text
        assert res.json()["qc_status"] == "failed"
        entry = db.query(AuditLog).filter(AuditLog.action == "lot.qc_failed", AuditLog.entity_id == lot.id).one()
        assert entry.note == "MFI shift 40%"
        assert entry.user_id == supervisor.id

    def test_approve_note_recorded(self, client, db, lab, supervisor):
        _, _, lot = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        res = self._set_qc(client, supervisor, lot, "approved", "Within 10% of current lot")

        assert res.status_code == 200, res.text
        entry = db.query(AuditLog).filter(AuditLog.action == "lot.qc_approved", AuditLog.entity_id == lot.id).one()
        assert entry.note == "Within 10% of current lot"

    def test_tech_cannot_fail_lot(self, client, db, lab, tech):
        _, _, lot = _sealed_vial(db, lab, qc_status=QCStatus.PENDING)

        assert self._set_qc(client, tech, lot, "failed", "Looks off").status_code == 403

    def test_cannot_fail_other_labs_lot(self, client, db, lab, supervisor):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        _, _, lot = _sealed_vial(db, other, qc_status=QCStatus.PENDING)

        assert self._set_qc(client, supervisor, lot, "failed", "Not ours").status_code == 404
        db.expire_all()
        assert db.get(Lot, lot.id).qc_status == QCStatus.PENDING


class TestUseFirstLots:
    """Scanning a lot names older lots to use first, but never a failed or expired one."""

    def _add_lot(self, db, lab, antibody, number, expiration_date, qc_status=QCStatus.APPROVED):
        """Add a lot with one sealed vial, expiring on the given date."""
        lot = Lot(
            id=uuid.uuid4(), lab_id=lab.id, antibody_id=antibody.id, lot_number=number,
            vendor_barcode=f"BC-{number}", expiration_date=expiration_date, qc_status=qc_status,
        )
        db.add_all([lot, Vial(id=uuid.uuid4(), lab_id=lab.id, lot_id=lot.id, status=VialStatus.SEALED)])
        db.commit()
        return lot

    def _older_lots(self, client, user, barcode):
        """The lot numbers a scan of `barcode` says to use first."""
        res = client.post("/api/scan/lookup", headers=_headers(user), json={"barcode": barcode})
        assert res.status_code == 200, res.text
        return [o["lot_number"] for o in res.json()["older_lots"]]

    def test_failed_and_expired_lots_are_not_use_first(self, client, db, lab, tech):
        antibody = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD4", fluorochrome="FITC")
        db.add(antibody)
        today = date.today()
        self._add_lot(db, lab, antibody, "GOOD-OLD", today + timedelta(days=10))
        self._add_lot(db, lab, antibody, "FAILED-OLD", today + timedelta(days=5), QCStatus.FAILED)
        self._add_lot(db, lab, antibody, "EXPIRED", today - timedelta(days=1))
        self._add_lot(db, lab, antibody, "NEW", today + timedelta(days=200))

        assert self._older_lots(client, tech, "BC-NEW") == ["GOOD-OLD"]
