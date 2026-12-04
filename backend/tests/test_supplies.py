"""Tests for general lab supplies: catalog, stock, pack sizes, lots and counts."""

import json
import uuid
from datetime import date, timedelta

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import AuditLog, Lab, Supply, SupplyBatch, SupplyMovement, User, UserRole
from app.services.supply_service import delete_lab_supplies


def _headers(user):
    """Bearer headers for a user, minted directly so tests skip the rate-limited login."""
    token = create_access_token({
        "sub": str(user.id),
        "lab_id": str(user.lab_id),
        "role": user.role.value,
    })
    return {"Authorization": f"Bearer {token}"}


def _make_user(db, lab, role, email):
    """Add an active user with a known password to a lab."""
    user = User(
        id=uuid.uuid4(),
        lab_id=lab.id,
        email=email,
        hashed_password=hash_password("password123"),
        full_name=email.split("@")[0].title(),
        role=role,
        is_active=True,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture()
def tech_headers(db, lab):
    """Auth headers for a tech in the test lab."""
    return _headers(_make_user(db, lab, UserRole.TECH, "tech@test.com"))


@pytest.fixture()
def other_lab_headers(db):
    """Auth headers for the admin of a second lab."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return _headers(_make_user(db, other, UserRole.LAB_ADMIN, "other@test.com"))


def _create(client, headers, **fields):
    """Create a supply (gloves, counted in boxes, bought in cases of 10 unless overridden) and return it."""
    body = {"name": "Nitrile gloves, M", "unit_name": "box", "package_name": "case", "units_per_package": 10}
    body.update(fields)
    resp = client.post("/api/supplies/", json=body, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _receive(client, headers, supply_id, **fields):
    """Receive stock of a supply through the API and return the result."""
    resp = client.post(f"/api/supplies/{supply_id}/receive", json=fields, headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ── Catalog ────────────────────────────────────────────────────────────────


def test_supervisor_creates_and_tech_cannot(client, auth_headers, tech_headers):
    supply = _create(client, auth_headers, low_stock_threshold=5, reorder_quantity=2)
    assert supply["on_hand"] == 0
    assert supply["is_low"] is True

    resp = client.post("/api/supplies/", json={"name": "Tips"}, headers=tech_headers)
    assert resp.status_code == 403


def test_create_audits(client, db, auth_headers):
    supply = _create(client, auth_headers)
    row = db.query(AuditLog).filter(AuditLog.entity_id == uuid.UUID(supply["id"])).one()
    assert row.action == "supply.created"
    assert json.loads(row.after_state)["units_per_package"] == 10


def test_update_cannot_clear_required_field(client, auth_headers):
    supply = _create(client, auth_headers)
    resp = client.patch(f"/api/supplies/{supply['id']}", json={"unit_name": None}, headers=auth_headers)
    assert resp.status_code == 422


def test_update_low_stock_amount_anytime(client, db, auth_headers, tech_headers):
    supply = _create(client, auth_headers)
    resp = client.patch(f"/api/supplies/{supply['id']}", json={"low_stock_threshold": 3}, headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["low_stock_threshold"] == 3
    actions = [a for (a,) in db.query(AuditLog.action).filter(AuditLog.entity_type == "supply")]
    assert "supply.updated" in actions

    resp = client.patch(f"/api/supplies/{supply['id']}", json={"low_stock_threshold": 1}, headers=tech_headers)
    assert resp.status_code == 403


def test_other_lab_cannot_see_or_change(client, auth_headers, other_lab_headers):
    supply = _create(client, auth_headers)
    sid = supply["id"]
    assert client.get("/api/supplies/", headers=other_lab_headers).json() == []
    assert client.get(f"/api/supplies/{sid}", headers=other_lab_headers).status_code == 404
    assert client.get(f"/api/supplies/{sid}/movements", headers=other_lab_headers).status_code == 404
    assert client.patch(f"/api/supplies/{sid}", json={"name": "x"}, headers=other_lab_headers).status_code == 404
    assert client.post(f"/api/supplies/{sid}/receive", json={"quantity": 1}, headers=other_lab_headers).status_code == 404
    assert client.post(f"/api/supplies/{sid}/use", json={"quantity": 1}, headers=other_lab_headers).status_code == 404
    assert client.post(f"/api/supplies/{sid}/archive", headers=other_lab_headers).status_code == 404
    resp = client.post(
        "/api/supplies/count", json={"entries": [{"supply_id": sid, "counted": 50}]}, headers=other_lab_headers,
    )
    assert resp.status_code == 404


def test_lab_with_supplies_off_is_refused(client, db, lab, auth_headers):
    lab.settings = {"supplies_enabled": False}
    db.commit()
    assert client.get("/api/supplies/", headers=auth_headers).status_code == 403
    assert client.post("/api/supplies/", json={"name": "Tips"}, headers=auth_headers).status_code == 403


def test_super_admin_without_lab_gets_clear_error(client, super_token):
    resp = client.get("/api/supplies/", headers={"Authorization": f"Bearer {super_token}"})
    assert resp.status_code == 400


# ── Receiving and pack sizes ───────────────────────────────────────────────


def test_receive_in_cases_converts_to_boxes(client, db, auth_headers):
    supply = _create(client, auth_headers, low_stock_threshold=5)
    out = _receive(client, auth_headers, supply["id"], quantity=2, in_packages=True)
    assert out["on_hand"] == 20
    assert out["is_low"] is False
    out = _receive(client, auth_headers, supply["id"], quantity=3)
    assert out["on_hand"] == 23
    # An untracked supply keeps one batch, so its count stays one number.
    assert len(out["batches"]) == 1
    moves = db.query(SupplyMovement).order_by(SupplyMovement.created_at).all()
    assert sorted(m.quantity for m in moves) == [3, 20]
    assert db.query(AuditLog).filter(AuditLog.action == "supply.received").count() == 2


def test_tracked_supply_requires_lot_and_expiry(client, auth_headers):
    supply = _create(client, auth_headers, name="Lysing solution", tracks_expiry=True)
    url = f"/api/supplies/{supply['id']}/receive"
    assert client.post(url, json={"quantity": 1}, headers=auth_headers).status_code == 422
    assert client.post(url, json={"quantity": 1, "lot_number": "L1"}, headers=auth_headers).status_code == 422
    resp = client.post(url, json={"quantity": 1, "lot_number": "L1", "no_expiration_date": True}, headers=auth_headers)
    assert resp.status_code == 200


def test_archived_supply_refuses_stock_changes(client, db, auth_headers, tech_headers):
    supply = _create(client, auth_headers)
    _receive(client, auth_headers, supply["id"], quantity=5)
    assert client.post(f"/api/supplies/{supply['id']}/archive", headers=tech_headers).status_code == 403
    assert client.post(f"/api/supplies/{supply['id']}/archive", headers=auth_headers).status_code == 200
    assert client.post(f"/api/supplies/{supply['id']}/use", json={"quantity": 1}, headers=tech_headers).status_code == 409
    assert client.post(f"/api/supplies/{supply['id']}/receive", json={"quantity": 1}, headers=tech_headers).status_code == 409
    assert client.get("/api/supplies/", headers=auth_headers).json() == []
    assert len(client.get("/api/supplies/?include_inactive=true", headers=auth_headers).json()) == 1
    resp = client.post("/api/supplies/count", json={"entries": [{"supply_id": supply["id"], "counted": 9}]}, headers=tech_headers)
    assert resp.status_code == 409
    assert client.post(f"/api/supplies/{supply['id']}/restore", headers=tech_headers).status_code == 403
    assert client.post(f"/api/supplies/{supply['id']}/restore", headers=auth_headers).json()["is_active"] is True
    actions = [a for (a,) in db.query(AuditLog.action).filter(AuditLog.entity_type == "supply")]
    assert "supply.archived" in actions and "supply.restored" in actions


# ── Using stock ────────────────────────────────────────────────────────────


def test_use_takes_soonest_expiring_lot_first(client, db, auth_headers, tech_headers):
    supply = _create(client, auth_headers, name="FACS buffer", tracks_expiry=True, unit_name="bottle")
    later = (date.today() + timedelta(days=90)).isoformat()
    sooner = (date.today() + timedelta(days=10)).isoformat()
    _receive(client, auth_headers, supply["id"], quantity=3, lot_number="LATE", expiration_date=later)
    _receive(client, auth_headers, supply["id"], quantity=2, lot_number="SOON", expiration_date=sooner)

    resp = client.post(f"/api/supplies/{supply['id']}/use", json={"quantity": 3}, headers=tech_headers)
    assert resp.status_code == 200
    lots = {b["lot_number"]: b["quantity"] for b in resp.json()["batches"]}
    assert lots == {"LATE": 2}
    assert db.query(AuditLog).filter(AuditLog.action == "supply.used").count() == 1


def test_expired_stock_does_not_count_and_cannot_be_used(client, db, auth_headers, tech_headers):
    supply = _create(client, auth_headers, name="Buffer", tracks_expiry=True, low_stock_threshold=2)
    past = (date.today() - timedelta(days=1)).isoformat()
    out = _receive(client, auth_headers, supply["id"], quantity=4, lot_number="OLD", expiration_date=past)
    assert out["on_hand"] == 0
    assert out["expired_quantity"] == 4
    assert out["is_low"] is True

    url = f"/api/supplies/{supply['id']}/use"
    assert client.post(url, json={"quantity": 1}, headers=tech_headers).status_code == 409
    batch_id = out["batches"][0]["id"]
    assert client.post(url, json={"quantity": 1, "batch_id": batch_id}, headers=tech_headers).status_code == 409

    resp = client.post(
        f"/api/supplies/{supply['id']}/discard", json={"batch_id": batch_id, "reason": "Expired"}, headers=tech_headers,
    )
    assert resp.status_code == 200
    assert resp.json()["expired_quantity"] == 0
    assert db.query(AuditLog).filter(AuditLog.action == "supply.discarded").count() == 1


def test_cannot_use_more_than_on_hand(client, auth_headers, tech_headers):
    supply = _create(client, auth_headers)
    _receive(client, auth_headers, supply["id"], quantity=2)
    resp = client.post(f"/api/supplies/{supply['id']}/use", json={"quantity": 3}, headers=tech_headers)
    assert resp.status_code == 409
    assert "Only 2 on hand" in resp.json()["detail"]


def test_read_only_cannot_change_stock(client, db, lab, auth_headers):
    viewer = _headers(_make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com"))
    supply = _create(client, auth_headers)
    _receive(client, auth_headers, supply["id"], quantity=2)
    assert client.get("/api/supplies/", headers=viewer).status_code == 200
    assert client.post(f"/api/supplies/{supply['id']}/use", json={"quantity": 1}, headers=viewer).status_code == 403
    assert client.post(f"/api/supplies/{supply['id']}/receive", json={"quantity": 1}, headers=viewer).status_code == 403
    resp = client.post("/api/supplies/count", json={"entries": [{"supply_id": supply["id"], "counted": 0}]}, headers=viewer)
    assert resp.status_code == 403
    batch_id = client.get(f"/api/supplies/{supply['id']}", headers=viewer).json()["batches"][0]["id"]
    resp = client.post(f"/api/supplies/{supply['id']}/discard", json={"batch_id": batch_id, "reason": "x"}, headers=viewer)
    assert resp.status_code == 403


# ── Stock counts ───────────────────────────────────────────────────────────


def test_bulk_count_sets_stock_and_records_last_counted(client, db, auth_headers, tech_headers):
    gloves = _create(client, auth_headers)
    tips = _create(client, auth_headers, name="200 uL tips", unit_name="rack", package_name=None, units_per_package=1)
    _receive(client, auth_headers, gloves["id"], quantity=10)

    resp = client.post(
        "/api/supplies/count",
        json={
            "entries": [{"supply_id": gloves["id"], "counted": 7}, {"supply_id": tips["id"], "counted": 12}],
            "note": "Monthly count",
        },
        headers=tech_headers,
    )
    assert resp.status_code == 200, resp.text
    by_name = {s["name"]: s for s in resp.json()}
    assert by_name["Nitrile gloves, M"]["on_hand"] == 7
    assert by_name["200 uL tips"]["on_hand"] == 12
    assert by_name["200 uL tips"]["last_counted_at"] is not None

    counted = db.query(SupplyMovement).filter(SupplyMovement.kind == "counted").all()
    assert sorted(m.quantity for m in counted) == [-3, 12]
    audits = db.query(AuditLog).filter(AuditLog.action == "supply.counted").all()
    assert len(audits) == 2
    assert all(a.note == "Monthly count" for a in audits)


def test_count_tracked_supply_needs_a_lot(client, auth_headers):
    supply = _create(client, auth_headers, name="Buffer", tracks_expiry=True)
    resp = client.post("/api/supplies/count", json={"entries": [{"supply_id": supply["id"], "counted": 3}]}, headers=auth_headers)
    assert resp.status_code == 422


def test_count_sheet_pdf(client, auth_headers):
    supply = _create(client, auth_headers, location="Room 210, shelf B")
    _receive(client, auth_headers, supply["id"], quantity=4)
    resp = client.get("/api/supplies/count-sheet.pdf", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.content.startswith(b"%PDF")


def test_movements_history(client, auth_headers, tech_headers):
    supply = _create(client, auth_headers)
    _receive(client, auth_headers, supply["id"], quantity=5)
    client.post(f"/api/supplies/{supply['id']}/use", json={"quantity": 2, "note": "Bench 3"}, headers=tech_headers)
    moves = client.get(f"/api/supplies/{supply['id']}/movements", headers=tech_headers).json()
    assert [m["kind"] for m in moves] == ["used", "received"]
    assert moves[0]["quantity"] == -2
    assert moves[0]["user_name"] == "Tech"


def test_turning_off_expiry_with_several_lots_is_refused(client, auth_headers):
    supply = _create(client, auth_headers, name="Buffer", tracks_expiry=True)
    _receive(client, auth_headers, supply["id"], quantity=1, lot_number="A", no_expiration_date=True)
    _receive(client, auth_headers, supply["id"], quantity=1, lot_number="B", no_expiration_date=True)
    resp = client.patch(f"/api/supplies/{supply['id']}", json={"tracks_expiry": False}, headers=auth_headers)
    assert resp.status_code == 409


def test_delete_lab_supplies_only_touches_that_lab(client, db, lab, auth_headers, other_lab_headers):
    _receive(client, auth_headers, _create(client, auth_headers)["id"], quantity=3)
    _receive(client, other_lab_headers, _create(client, other_lab_headers)["id"], quantity=3)
    delete_lab_supplies(db, lab.id)
    db.commit()
    assert db.query(Supply).filter(Supply.lab_id == lab.id).count() == 0
    assert db.query(SupplyBatch).filter(SupplyBatch.lab_id == lab.id).count() == 0
    assert db.query(SupplyMovement).filter(SupplyMovement.lab_id == lab.id).count() == 0
    assert db.query(Supply).count() == 1
    assert db.query(SupplyMovement).count() == 1


def test_discard_guards(client, db, auth_headers, tech_headers, other_lab_headers):
    supply = _create(client, auth_headers, name="Buffer", tracks_expiry=True)
    out = _receive(client, auth_headers, supply["id"], quantity=3, lot_number="A", no_expiration_date=True)
    url = f"/api/supplies/{supply['id']}/discard"
    body = {"batch_id": out["batches"][0]["id"], "quantity": 4, "reason": "Spilled"}
    assert client.post(url, json=body, headers=tech_headers).status_code == 409
    assert client.post(url, json={**body, "quantity": 1}, headers=other_lab_headers).status_code == 404
    assert client.post(url, json={**body, "reason": ""}, headers=tech_headers).status_code == 422

    # Leftover stock of an archived supply can still be cleared out.
    client.post(f"/api/supplies/{supply['id']}/archive", headers=auth_headers)
    resp = client.post(url, json={**body, "quantity": 1}, headers=tech_headers)
    assert resp.status_code == 200
    assert resp.json()["on_hand"] == 2


def test_turning_off_expiry_keeps_the_remaining_lot_counting(client, db, auth_headers, tech_headers):
    supply = _create(client, auth_headers, name="Buffer", tracks_expiry=True)
    soon = (date.today() + timedelta(days=5)).isoformat()
    _receive(client, auth_headers, supply["id"], quantity=4, lot_number="A", expiration_date=soon)
    resp = client.patch(f"/api/supplies/{supply['id']}", json={"tracks_expiry": False}, headers=auth_headers)
    assert resp.status_code == 200
    batch = resp.json()["batches"][0]
    assert batch["lot_number"] is None and batch["expiration_date"] is None

    out = _receive(client, auth_headers, supply["id"], quantity=1)
    assert out["on_hand"] == 5
    assert len(out["batches"]) == 1
