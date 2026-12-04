"""A new lot needs an expiration date unless the user says none is printed.

A lot with no date never expires in LabAid, so it would keep counting as
usable stock forever. Leaving the date blank must be a deliberate choice,
and the audit entry records it.
"""

import uuid
from datetime import date, timedelta

import pytest

from app.models.models import Antibody, AuditLog, Lot, LotRequest, UserRole
from tests.test_orders import _headers, _make_user


@pytest.fixture()
def tech(db, lab):
    """A tech in the test lab, who registers lots."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def antibody(db, lab):
    """A reagent in the test lab to register lots for."""
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD19", fluorochrome="PE")
    db.add(ab)
    db.commit()
    return ab


def _create_lot(client, user, antibody, **fields):
    """Create a lot through the API with the given fields."""
    return client.post(
        "/api/lots/",
        headers=_headers(user),
        json={"antibody_id": str(antibody.id), "lot_number": "L-100", **fields},
    )


def _created_note(db, lot_id):
    """The note on the lot's creation audit row."""
    entry = db.query(AuditLog).filter(AuditLog.action == "lot.created", AuditLog.entity_id == lot_id).one()
    return entry.note


class TestCreateLot:
    """A new lot needs an expiry date unless the user says none is printed, which is noted
    in the audit log, as is a lot that arrives already expired.
    """
    def test_blank_expiry_refused(self, client, db, tech, antibody):
        res = _create_lot(client, tech, antibody)

        assert res.status_code == 400
        assert "No expiry printed" in res.json()["detail"]
        assert db.query(Lot).filter(Lot.antibody_id == antibody.id).count() == 0

    def test_no_expiry_printed_allowed_and_audited(self, client, db, tech, antibody):
        res = _create_lot(client, tech, antibody, no_expiration_date=True)

        assert res.status_code == 200, res.text
        assert res.json()["expiration_date"] is None
        assert _created_note(db, uuid.UUID(res.json()["id"])) == "No expiration date printed on the vial"

    def test_dated_lot_has_no_note(self, client, db, tech, antibody):
        expires = date.today() + timedelta(days=200)

        res = _create_lot(client, tech, antibody, expiration_date=expires.isoformat())

        assert res.status_code == 200, res.text
        assert res.json()["expiration_date"] == expires.isoformat()
        assert _created_note(db, uuid.UUID(res.json()["id"])) is None


    def test_already_expired_lot_is_noted(self, client, db, tech, antibody):
        expired = date.today() - timedelta(days=5)

        res = _create_lot(client, tech, antibody, expiration_date=expired.isoformat())

        assert res.status_code == 200, res.text
        assert _created_note(db, uuid.UUID(res.json()["id"])) == f"Received already expired (expired {expired.isoformat()})"


class TestLotRequest:
    """A tech's new-lot request has the same expiry rule, and the choice carries through approval."""
    def _submit(self, client, user, **fields):
        """Submit a new-lot request through the API with the given fields."""
        return client.post(
            "/api/lot-requests/",
            headers=_headers(user),
            json={
                "barcode": "0101234567890128",
                "lot_number": "L-200",
                "quantity": 2,
                "proposed_antibody": {"target": "CD20", "fluorochrome": "FITC"},
                **fields,
            },
        )

    def test_blank_expiry_refused(self, client, db, lab, tech):
        assert self._submit(client, tech).status_code == 400
        assert db.query(LotRequest).filter(LotRequest.lab_id == lab.id).count() == 0

    def test_no_expiry_printed_allowed(self, client, db, lab, tech):
        res = self._submit(client, tech, no_expiration_date=True)

        assert res.status_code == 200, res.text
        assert db.query(LotRequest).filter(LotRequest.lab_id == lab.id).count() == 1

    def test_choice_carries_through_approval(self, client, db, lab, tech):
        supervisor = _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        req_id = self._submit(client, tech, no_expiration_date=True).json()["id"]

        res = client.patch(f"/api/lot-requests/{req_id}/approve", headers=_headers(supervisor))

        assert res.status_code == 200, res.text
        lot = db.query(Lot).filter(Lot.lab_id == lab.id, Lot.lot_number == "L-200").one()
        assert _created_note(db, lot.id) == "Created from lot request; No expiration date printed on the vial"

