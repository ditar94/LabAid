"""Integration tests for reagent ordering endpoints."""

import csv
import io
import json
import uuid
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from app.core.security import create_access_token, hash_password
from app.models.models import (
    Antibody,
    AuditLog,
    Designation,
    Lab,
    Lot,
    QCStatus,
    ReagentOrder,
    ReagentOrderDocument,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from app.services.order_service import sealed_stock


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
def tech(db, lab):
    """A tech in the test lab: can request and receive orders but not approve or place them."""
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def tech_headers(tech):
    """Auth headers for the test lab's tech."""
    return _headers(tech)


@pytest.fixture()
def antibody(db, lab):
    """The test lab's CD3 FITC reagent, with vendor and catalog number so orders can copy them."""
    ab = Antibody(
        id=uuid.uuid4(),
        lab_id=lab.id,
        target="CD3",
        fluorochrome="FITC",
        vendor="BioLegend",
        catalog_number="300406",
        designation=Designation.RUO,
    )
    db.add(ab)
    db.commit()
    db.refresh(ab)
    return ab


def _make_lot(db, lab, antibody, number="LOT-001"):
    """Add a lot of the reagent, pending QC, for receiving deliveries into."""
    lot = Lot(
        id=uuid.uuid4(),
        lab_id=lab.id,
        antibody_id=antibody.id,
        lot_number=number,
        qc_status=QCStatus.PENDING,
    )
    db.add(lot)
    db.commit()
    db.refresh(lot)
    return lot


def _request(client, headers, **body):
    """Create an order through the API as the given user."""
    return client.post("/api/orders/", json=body, headers=headers)


def _make_order(db, lab, requester, status=ReagentOrderStatus.REQUESTED, **fields):
    """Insert an order directly so tests can start from any status."""
    order = ReagentOrder(
        lab_id=lab.id,
        item_name=fields.pop("item_name", "Free-text item"),
        quantity=fields.pop("quantity", 2),
        requested_by=requester.id,
        status=status,
        **fields,
    )
    db.add(order)
    db.commit()
    db.refresh(order)
    return order


@pytest.fixture()
def other_lab(db):
    """A second lab, for checking that one lab never sees or changes another's orders."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return other


@pytest.fixture()
def other_tech(db, other_lab):
    """A tech in the other lab."""
    return _make_user(db, other_lab, UserRole.TECH, "tech@other.com")


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture order emails instead of sending them."""
    captured = []
    monkeypatch.setattr("app.routers.orders.send_order_emails", lambda emails: captured.extend(emails))
    return captured


def _csv_rows(res):
    """Parse a CSV export response into rows."""
    return list(csv.reader(io.StringIO(res.text)))


def _utc(*args):
    """A timezone-aware UTC datetime, the way the database stores timestamps."""
    return datetime(*args, tzinfo=timezone.utc)


def _audit_rows(db, order_id):
    """Every audit row written about one order."""
    return db.query(AuditLog).filter(AuditLog.entity_id == uuid.UUID(str(order_id))).all()


def _audit_by_action(db, order_id):
    """Audit rows keyed by action. Rows written in one request can share a timestamp, so order isn't reliable."""
    rows = _audit_rows(db, order_id)
    by_action = {r.action: r for r in rows}
    assert len(by_action) == len(rows), "expected one audit row per action"
    return by_action


def _state(raw):
    """Decode an audit row's before or after state (stored as JSON text)."""
    return json.loads(raw) if raw else None


class TestCreateOrder:
    """Creating an order: a tech's request waits for approval, a supervisor's is approved at
    once unless the lab turned approval off, and the reagent must belong to the caller's
    lab.
    """
    def test_tech_request_waits_for_approval(self, client, tech_headers, antibody):
        res = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=3)
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "requested"
        assert data["vendor"] == "BioLegend"
        assert data["catalog_number"] == "300406"
        assert data["antibody_label"] == "CD3-FITC"
        assert data["requested_by_name"] == "Tech"

    def test_supervisor_request_is_auto_approved(self, client, auth_headers, antibody):
        res = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=2)
        assert res.json()["status"] == "approved"
        assert res.json()["approved_by_name"] == "Test Admin"

    def test_lab_can_turn_off_approval(self, client, db, lab, tech_headers, antibody):
        lab.settings = {"order_approval_required": False}
        db.commit()
        res = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=2)
        assert res.json()["status"] == "approved"

    def test_free_text_item(self, client, tech_headers):
        res = _request(client, tech_headers, item_name="FACS tubes 5 mL", vendor="Corning", quantity=10, unit_price="42.50")
        assert res.status_code == 200
        assert res.json()["item_name"] == "FACS tubes 5 mL"
        assert res.json()["unit_price"] == "42.50"

    def test_requires_antibody_or_name(self, client, tech_headers):
        assert _request(client, tech_headers, quantity=1).status_code == 422

    def test_quantity_must_be_positive(self, client, tech_headers, antibody):
        assert _request(client, tech_headers, antibody_id=str(antibody.id), quantity=0).status_code == 422

    def test_antibody_from_other_lab_rejected(self, client, db, tech_headers):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        foreign = Antibody(id=uuid.uuid4(), lab_id=other.id, target="CD4", designation=Designation.RUO)
        db.add(foreign)
        db.commit()
        res = _request(client, tech_headers, antibody_id=str(foreign.id), quantity=1)
        assert res.status_code == 404

    def test_super_admin_without_lab_gets_clean_error(self, client, super_admin, super_token):
        res = client.post("/api/orders/", json={"item_name": "Tubes", "quantity": 1}, headers={"Authorization": f"Bearer {super_token}"})
        assert res.status_code == 400

    def test_read_only_cannot_request(self, client, db, lab, antibody):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        res = _request(client, _headers(viewer), antibody_id=str(antibody.id), quantity=1)
        assert res.status_code == 403


class TestApproval:
    """Approving and rejecting requests, and the pending count approvers see."""
    def test_approve_and_reject(self, client, tech_headers, auth_headers, antibody):
        a = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        b = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()

        assert client.get("/api/orders/pending-count", headers=auth_headers).json()["count"] == 2

        res = client.post(f"/api/orders/{a['id']}/approve", headers=auth_headers)
        assert res.json()["status"] == "approved"

        res = client.post(f"/api/orders/{b['id']}/reject", json={"rejection_note": " "}, headers=auth_headers)
        assert res.status_code == 400
        res = client.post(f"/api/orders/{b['id']}/reject", json={"rejection_note": "Still have plenty"}, headers=auth_headers)
        assert res.json()["status"] == "rejected"
        assert res.json()["rejection_note"] == "Still have plenty"

        assert client.get("/api/orders/pending-count", headers=auth_headers).json()["count"] == 0

    def test_tech_cannot_approve(self, client, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        res = client.post(f"/api/orders/{order['id']}/approve", headers=tech_headers)
        assert res.status_code == 403

    def test_cannot_approve_twice(self, client, auth_headers, antibody):
        order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()
        res = client.post(f"/api/orders/{order['id']}/approve", headers=auth_headers)
        assert res.status_code == 400


class TestOrderAndReceive:
    """Placing an order and receiving it, including partial deliveries, the wrong reagent,
    and orders not yet approved.
    """
    def test_full_flow_with_partial_delivery(self, client, db, lab, auth_headers, tech_headers, antibody):
        order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=5).json()

        res = client.post(
            f"/api/orders/{order['id']}/order",
            json={"po_number": "PO-123", "expected_date": "2026-12-15"},
            headers=auth_headers,
        )
        assert res.json()["status"] == "ordered"
        assert res.json()["po_number"] == "PO-123"
        assert res.json()["ordered_by_name"] == "Test Admin"

        res = client.post(f"/api/orders/{order['id']}/backorder", json={"expected_date": "2027-01-10"}, headers=auth_headers)
        assert res.json()["status"] == "backordered"
        assert res.json()["expected_date"] == "2027-01-10"

        lot1 = _make_lot(db, lab, antibody, "LOT-A")
        res = client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot1.id), "quantity": 2}, headers=tech_headers)
        data = res.json()
        assert data["status"] == "backordered"
        assert data["quantity_received"] == 2
        assert data["receipts"][0]["lot_number"] == "LOT-A"

        lot2 = _make_lot(db, lab, antibody, "LOT-B")
        res = client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot2.id), "quantity": 3}, headers=tech_headers)
        data = res.json()
        assert data["status"] == "received"
        assert data["quantity_received"] == 5
        assert data["received_at"] is not None
        assert len(data["receipts"]) == 2

        actions = [a.action for a in db.query(AuditLog).filter(AuditLog.entity_id == uuid.UUID(order["id"])).all()]
        assert actions.count("reagent_order.received") == 2
        assert "reagent_order.ordered" in actions
        assert "reagent_order.backordered" in actions

    def test_receive_rejects_wrong_antibody(self, client, db, lab, auth_headers, antibody):
        other_ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD8", designation=Designation.RUO)
        db.add(other_ab)
        db.commit()
        order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()
        lot = _make_lot(db, lab, other_ab)
        res = client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert res.status_code == 400

    def test_receive_links_free_text_order(self, client, db, lab, auth_headers, antibody):
        order = _request(client, auth_headers, item_name="New CD3 clone", quantity=1).json()
        lot = _make_lot(db, lab, antibody)
        res = client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert res.json()["antibody_id"] == str(antibody.id)
        assert res.json()["status"] == "received"

    def test_cannot_receive_unapproved(self, client, db, lab, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        lot = _make_lot(db, lab, antibody)
        res = client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=tech_headers)
        assert res.status_code == 400


class TestCancelAndEdit:
    """Who may cancel or edit an order, and at which statuses."""
    def test_requester_can_cancel_own_request(self, client, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        res = client.post(f"/api/orders/{order['id']}/cancel", json={"cancel_note": "Found a spare"}, headers=tech_headers)
        assert res.json()["status"] == "cancelled"
        assert res.json()["cancel_note"] == "Found a spare"

    def test_tech_cannot_cancel_approved_order(self, client, tech_headers, auth_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        client.post(f"/api/orders/{order['id']}/approve", headers=auth_headers)
        res = client.post(f"/api/orders/{order['id']}/cancel", json={}, headers=tech_headers)
        assert res.status_code == 403

    def test_edit_own_request(self, client, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        res = client.patch(f"/api/orders/{order['id']}", json={"quantity": 4, "cost_center": "PI-Smith"}, headers=tech_headers)
        assert res.json()["quantity"] == 4
        assert res.json()["cost_center"] == "PI-Smith"

    def test_quantity_cannot_drop_below_received(self, client, db, lab, auth_headers, antibody):
        order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=5).json()
        lot = _make_lot(db, lab, antibody)
        client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 3}, headers=auth_headers)
        res = client.patch(f"/api/orders/{order['id']}", json={"quantity": 2}, headers=auth_headers)
        assert res.status_code == 400

    def test_edit_cannot_clear_both_antibody_and_name(self, client, tech_headers):
        order = _request(client, tech_headers, item_name="FACS tubes", quantity=1).json()
        res = client.patch(f"/api/orders/{order['id']}", json={"item_name": "  "}, headers=tech_headers)
        assert res.status_code == 400
        assert res.json()["detail"] == "Choose an antibody or enter an item name"

    def test_other_tech_cannot_edit(self, client, db, lab, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        other = _make_user(db, lab, UserRole.TECH, "other@test.com")
        res = client.patch(f"/api/orders/{order['id']}", json={"quantity": 9}, headers=_headers(other))
        assert res.status_code == 403


class TestListing:
    """Listing orders: the open-only filter, and never seeing another lab's orders."""
    def test_open_only_and_lab_scoping(self, client, db, auth_headers, antibody):
        open_order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()
        done = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()
        client.post(f"/api/orders/{done['id']}/cancel", json={}, headers=auth_headers)

        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        other_user = User(id=uuid.uuid4(), lab_id=other.id, email="x@other.com", hashed_password="x", full_name="X", role=UserRole.TECH)
        db.add(other_user)
        db.commit()
        db.add(ReagentOrder(lab_id=other.id, item_name="Not ours", quantity=1, requested_by=other_user.id))
        db.commit()

        all_ids = {o["id"] for o in client.get("/api/orders/", headers=auth_headers).json()}
        assert all_ids == {open_order["id"], done["id"]}

        open_ids = {o["id"] for o in client.get("/api/orders/?open_only=true", headers=auth_headers).json()}
        assert open_ids == {open_order["id"]}

    def test_other_lab_order_not_found(self, client, db, auth_headers):
        other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
        db.add(other)
        db.commit()
        other_user = User(id=uuid.uuid4(), lab_id=other.id, email="y@other.com", hashed_password="x", full_name="Y", role=UserRole.TECH)
        db.add(other_user)
        db.commit()
        foreign = ReagentOrder(lab_id=other.id, item_name="Not ours", quantity=1, requested_by=other_user.id)
        db.add(foreign)
        db.commit()
        res = client.post(f"/api/orders/{foreign.id}/approve", headers=auth_headers)
        assert res.status_code == 404


class TestCrossLab:
    """Every order-scoped endpoint must 404 on another lab's order, even when the action would otherwise succeed."""

    @pytest.mark.parametrize("method,action,status,body", [
        ("patch", "", ReagentOrderStatus.REQUESTED, {"quantity": 9}),
        ("post", "/reject", ReagentOrderStatus.REQUESTED, {"rejection_note": "No"}),
        ("post", "/order", ReagentOrderStatus.APPROVED, {}),
        ("post", "/backorder", ReagentOrderStatus.ORDERED, {}),
        ("post", "/cancel", ReagentOrderStatus.REQUESTED, {}),
    ])
    def test_foreign_order_not_found(self, client, db, auth_headers, other_lab, other_tech, method, action, status, body):
        foreign = _make_order(db, other_lab, other_tech, status)
        res = getattr(client, method)(f"/api/orders/{foreign.id}{action}", json=body, headers=auth_headers)
        assert res.status_code == 404
        db.refresh(foreign)
        assert foreign.status == status
        assert foreign.quantity == 2

    def test_receive_foreign_order_not_found(self, client, db, lab, auth_headers, antibody, other_lab, other_tech):
        foreign = _make_order(db, other_lab, other_tech, ReagentOrderStatus.ORDERED)
        lot = _make_lot(db, lab, antibody)
        res = client.post(f"/api/orders/{foreign.id}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert res.status_code == 404
        db.refresh(foreign)
        assert foreign.quantity_received == 0

    def test_receive_rejects_foreign_lot(self, client, db, lab, admin_user, auth_headers, other_lab):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED)
        foreign_ab = Antibody(id=uuid.uuid4(), lab_id=other_lab.id, target="CD4", designation=Designation.RUO)
        db.add(foreign_ab)
        db.commit()
        foreign_lot = _make_lot(db, other_lab, foreign_ab)
        res = client.post(f"/api/orders/{order.id}/receive", json={"lot_id": str(foreign_lot.id), "quantity": 1}, headers=auth_headers)
        assert res.status_code == 404
        db.refresh(order)
        assert order.quantity_received == 0
        assert order.antibody_id is None

    def test_patch_rejects_foreign_antibody(self, client, db, lab, admin_user, auth_headers, other_lab):
        order = _make_order(db, lab, admin_user)
        foreign_ab = Antibody(id=uuid.uuid4(), lab_id=other_lab.id, target="CD4", designation=Designation.RUO)
        db.add(foreign_ab)
        db.commit()
        res = client.patch(f"/api/orders/{order.id}", json={"antibody_id": str(foreign_ab.id)}, headers=auth_headers)
        assert res.status_code == 404
        db.refresh(order)
        assert order.antibody_id is None

    def test_pending_count_ignores_other_labs(self, client, db, lab, tech, auth_headers, other_lab, other_tech):
        _make_order(db, lab, tech)
        _make_order(db, other_lab, other_tech)
        _make_order(db, other_lab, other_tech)
        assert client.get("/api/orders/pending-count", headers=auth_headers).json()["count"] == 1


class TestInvalidTransitions:
    """Every status change that isn't allowed from the order's current status is refused."""
    @pytest.mark.parametrize("action,status,body", [
        ("order", ReagentOrderStatus.ORDERED, {}),
        ("order", ReagentOrderStatus.RECEIVED, {}),
        ("order", ReagentOrderStatus.CANCELLED, {}),
        ("backorder", ReagentOrderStatus.REQUESTED, {}),
        ("backorder", ReagentOrderStatus.APPROVED, {}),
        ("backorder", ReagentOrderStatus.RECEIVED, {}),
        ("cancel", ReagentOrderStatus.RECEIVED, {}),
        ("cancel", ReagentOrderStatus.REJECTED, {}),
        ("cancel", ReagentOrderStatus.CANCELLED, {}),
        ("reject", ReagentOrderStatus.APPROVED, {"rejection_note": "No"}),
        ("approve", ReagentOrderStatus.CANCELLED, None),
    ])
    def test_rejected_without_change(self, client, db, lab, admin_user, auth_headers, action, status, body):
        order = _make_order(db, lab, admin_user, status)
        res = client.post(f"/api/orders/{order.id}/{action}", json=body, headers=auth_headers)
        assert res.status_code == 400
        db.refresh(order)
        assert order.status == status
        assert _audit_rows(db, order.id) == []

    def test_cannot_receive_completed_order(self, client, db, lab, admin_user, auth_headers, antibody):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.RECEIVED, antibody_id=antibody.id, quantity_received=1, quantity=2)
        lot = _make_lot(db, lab, antibody)
        res = client.post(f"/api/orders/{order.id}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert res.status_code == 400
        db.refresh(order)
        assert order.quantity_received == 1


class TestAuditTrail:
    """Each status change writes an audit row with the before and after state."""
    def test_each_transition_is_logged(self, client, db, lab, auth_headers, tech_headers, antibody):
        order_id = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=2).json()["id"]
        client.post(f"/api/orders/{order_id}/approve", headers=auth_headers)
        client.post(f"/api/orders/{order_id}/order", json={"po_number": "PO-9"}, headers=auth_headers)
        client.post(f"/api/orders/{order_id}/backorder", json={}, headers=auth_headers)
        lot = _make_lot(db, lab, antibody)
        client.post(f"/api/orders/{order_id}/receive", json={"lot_id": str(lot.id), "quantity": 2}, headers=auth_headers)

        rows = _audit_by_action(db, order_id)
        assert {a: ((_state(r.before_state) or {}).get("status"), _state(r.after_state)["status"]) for a, r in rows.items()} == {
            "reagent_order.requested": (None, "requested"),
            "reagent_order.approved": ("requested", "approved"),
            "reagent_order.ordered": ("approved", "ordered"),
            "reagent_order.backordered": ("ordered", "backordered"),
            "reagent_order.received": ("backordered", "received"),
        }
        assert all(r.entity_type == "reagent_order" and r.lab_id == lab.id and not r.is_support_action for r in rows.values())
        assert _state(rows["reagent_order.ordered"].after_state)["po_number"] == "PO-9"
        assert _state(rows["reagent_order.received"].after_state)["quantity_received"] == 2

    def test_auto_approval_is_noted(self, client, db, auth_headers, admin_user, antibody):
        order_id = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()["id"]
        rows = _audit_by_action(db, order_id)
        assert set(rows) == {"reagent_order.requested", "reagent_order.approved"}
        assert rows["reagent_order.approved"].note == "Auto-approved"
        assert _state(rows["reagent_order.approved"].after_state)["approved_by"] == str(admin_user.id)

    def test_reject_and_cancel_record_notes_and_actor(self, client, db, tech, tech_headers, auth_headers, admin_user, antibody):
        rejected = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()["id"]
        client.post(f"/api/orders/{rejected}/reject", json={"rejection_note": "Have plenty"}, headers=auth_headers)
        row = _audit_by_action(db, rejected)["reagent_order.rejected"]
        assert row.note == "Have plenty"
        assert _state(row.after_state)["rejection_note"] == "Have plenty"
        assert _state(row.after_state)["approved_by"] == str(admin_user.id)

        cancelled = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()["id"]
        client.post(f"/api/orders/{cancelled}/cancel", json={"cancel_note": "Found a spare"}, headers=tech_headers)
        row = _audit_by_action(db, cancelled)["reagent_order.cancelled"]
        assert (_state(row.before_state)["status"], _state(row.after_state)["status"]) == ("requested", "cancelled")
        assert _state(row.after_state)["cancel_note"] == "Found a spare"
        assert _state(row.after_state)["cancelled_by"] == str(tech.id)

    def test_notes_only_edit_changes_snapshot(self, client, db, tech_headers, antibody):
        order_id = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()["id"]
        client.patch(f"/api/orders/{order_id}", json={"notes": "Need by Friday"}, headers=tech_headers)
        row = _audit_by_action(db, order_id)["reagent_order.updated"]
        assert _state(row.before_state)["notes"] is None
        assert _state(row.after_state)["notes"] == "Need by Friday"

    def test_impersonated_actions_are_flagged(self, client, db, lab, super_admin, antibody):
        token = create_access_token({
            "sub": str(super_admin.id),
            "lab_id": str(lab.id),
            "role": super_admin.role.value,
            "impersonating": True,
        })
        headers = {"Authorization": f"Bearer {token}"}
        order_id = _request(client, headers, antibody_id=str(antibody.id), quantity=1).json()["id"]
        client.post(f"/api/orders/{order_id}/order", json={}, headers=headers)
        client.post(f"/api/orders/{order_id}/cancel", json={}, headers=headers)
        rows = _audit_by_action(db, order_id)
        assert set(rows) == {
            "reagent_order.requested", "reagent_order.approved", "reagent_order.ordered", "reagent_order.cancelled",
        }
        assert all(r.is_support_action for r in rows.values())


class TestQuantityGuards:
    """Receipts can't exceed what is still owed, the reagent can't change once something
    arrived, and lowering the quantity to what arrived completes the order.
    """
    def test_receive_capped_at_outstanding(self, client, db, lab, admin_user, auth_headers, antibody):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id, quantity=2)
        lot = _make_lot(db, lab, antibody)
        res = client.post(f"/api/orders/{order.id}/receive", json={"lot_id": str(lot.id), "quantity": 3}, headers=auth_headers)
        assert res.status_code == 400
        db.refresh(order)
        assert order.quantity_received == 0

    def test_antibody_locked_after_receipt(self, client, db, lab, admin_user, auth_headers, antibody):
        other_ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD8", designation=Designation.RUO)
        db.add(other_ab)
        db.commit()
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id, quantity=3, quantity_received=1)
        res = client.patch(f"/api/orders/{order.id}", json={"antibody_id": str(other_ab.id)}, headers=auth_headers)
        assert res.status_code == 400
        db.refresh(order)
        assert order.antibody_id == antibody.id

    def test_lowering_quantity_to_received_completes_order(self, client, db, lab, admin_user, auth_headers, antibody):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.BACKORDERED, antibody_id=antibody.id, quantity=5, quantity_received=3)
        res = client.patch(f"/api/orders/{order.id}", json={"quantity": 3}, headers=auth_headers)
        assert res.json()["status"] == "received"
        assert res.json()["received_at"] is not None


class TestRoles:
    """Approver-only actions and the pending count are refused for techs; read-only users
    can't change orders at all.
    """
    @pytest.mark.parametrize("action,status,body", [
        ("reject", ReagentOrderStatus.REQUESTED, {"rejection_note": "No"}),
        ("order", ReagentOrderStatus.APPROVED, {}),
        ("backorder", ReagentOrderStatus.ORDERED, {}),
    ])
    def test_tech_cannot_run_approver_actions(self, client, db, lab, tech, tech_headers, action, status, body):
        order = _make_order(db, lab, tech, status)
        res = client.post(f"/api/orders/{order.id}/{action}", json=body, headers=tech_headers)
        assert res.status_code == 403
        db.refresh(order)
        assert order.status == status

    def test_tech_cannot_read_pending_count(self, client, tech_headers):
        assert client.get("/api/orders/pending-count", headers=tech_headers).status_code == 403

    @pytest.mark.parametrize("action,body", [("cancel", {}), ("receive", None)])
    def test_read_only_cannot_change_orders(self, client, db, lab, antibody, action, body):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        order = _make_order(db, lab, viewer, ReagentOrderStatus.ORDERED, antibody_id=antibody.id)
        if body is None:
            body = {"lot_id": str(_make_lot(db, lab, antibody).id), "quantity": 1}
        res = client.post(f"/api/orders/{order.id}/{action}", json=body, headers=_headers(viewer))
        assert res.status_code == 403
        db.refresh(order)
        assert order.status == ReagentOrderStatus.ORDERED


class TestExports:
    """The purchasing list and order history exports: grouping by vendor, delivery days,
    date range, lab scoping, approver-only access and safe CSV cells.
    """
    def test_purchasing_list_groups_approved_orders_by_vendor(self, client, db, lab, auth_headers, antibody, other_lab, other_tech):
        _request(client, auth_headers, item_name="Tubes", vendor="Corning", quantity=10, unit_price="4.50")
        _request(client, auth_headers, antibody_id=str(antibody.id), quantity=2, unit_price="185")
        placed = _request(client, auth_headers, item_name="Beads", vendor="Abcam", quantity=1).json()
        client.post(f"/api/orders/{placed['id']}/order", json={}, headers=auth_headers)
        _make_order(db, other_lab, other_tech, ReagentOrderStatus.APPROVED, item_name="Other lab item", vendor="Acme")

        res = client.get("/api/orders/purchasing-list.csv", headers=auth_headers)
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        rows = _csv_rows(res)
        assert rows[0][:3] == ["Vendor", "Catalog #", "Item"]
        assert rows[1][:6] == ["BioLegend", "300406", "CD3-FITC", "2", "185.00", "370.00"]
        assert rows[2][:6] == ["Corning", "", "Tubes", "10", "4.50", "45.00"]
        assert len(rows) == 3

    def test_order_history_includes_delivery_days(self, client, db, lab, admin_user, auth_headers, antibody):
        _make_order(
            db, lab, admin_user, ReagentOrderStatus.RECEIVED, antibody_id=antibody.id, quantity=1, quantity_received=1,
            po_number="PO-9", ordered_at=_utc(2026, 3, 2, 23, 30), received_at=_utc(2026, 3, 9, 0, 15),
        )
        res = client.get("/api/orders/history.csv", headers=auth_headers)
        rows = _csv_rows(res)
        assert len(rows) == 2
        row = dict(zip(rows[0], rows[1]))
        assert row["Item"] == "CD3-FITC"
        assert row["Status"] == "received"
        assert row["PO #"] == "PO-9"
        assert row["Ordered"] == "2026-03-02"
        assert row["Delivered"] == "2026-03-09"
        assert row["Days to Deliver"] == "7"

    def test_order_history_excludes_other_labs(self, client, db, lab, admin_user, auth_headers, other_lab, other_tech):
        _make_order(db, lab, admin_user, item_name="Ours")
        _make_order(db, other_lab, other_tech, item_name="Theirs")
        items = [r[1] for r in _csv_rows(client.get("/api/orders/history.csv", headers=auth_headers))[1:]]
        assert items == ["Ours"]

    def test_order_history_date_range_is_inclusive(self, client, db, lab, admin_user, auth_headers):
        for name, created in [
            ("Feb 28 late", _utc(2026, 2, 28, 23, 59, 59)),
            ("Mar 1 start", _utc(2026, 3, 1, 0, 0, 0)),
            ("Mar 31 late", _utc(2026, 3, 31, 23, 59, 59)),
            ("Apr 1 start", _utc(2026, 4, 1, 0, 0, 0)),
        ]:
            _make_order(db, lab, admin_user, item_name=name, created_at=created)

        def items(query):
            res = client.get(f"/api/orders/history.csv{query}", headers=auth_headers)
            return sorted(r[1] for r in _csv_rows(res)[1:])

        assert items("?date_from=2026-03-01&date_to=2026-03-31") == ["Mar 1 start", "Mar 31 late"]
        assert items("?date_from=2026-03-01") == ["Apr 1 start", "Mar 1 start", "Mar 31 late"]
        assert items("?date_to=2026-02-28") == ["Feb 28 late"]

    @pytest.mark.parametrize("path", ["/api/orders/purchasing-list.csv", "/api/orders/history.csv"])
    def test_exports_neutralize_spreadsheet_formulas(self, client, db, lab, admin_user, auth_headers, path):
        _make_order(db, lab, admin_user, ReagentOrderStatus.APPROVED, item_name="=cmd|' /C calc'!A0", vendor="+Acme")
        row = dict(zip(*_csv_rows(client.get(path, headers=auth_headers))))
        assert row["Item"] == "'=cmd|' /C calc'!A0"
        assert row["Vendor"] == "'+Acme"

    def test_exports_need_approver(self, client, tech_headers):
        assert client.get("/api/orders/purchasing-list.csv", headers=tech_headers).status_code == 403
        assert client.get("/api/orders/history.csv", headers=tech_headers).status_code == 403


class TestNotifications:
    """Who is emailed about an order: active approvers on a request, the requester on each
    status change, nobody for demo labs or an approver's own order, with user text escaped.
    """
    def test_request_emails_only_active_approvers_in_the_lab(self, client, db, lab, admin_user, tech, tech_headers, antibody, sent, other_lab):
        supervisor = _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        inactive = _make_user(db, lab, UserRole.SUPERVISOR, "gone@test.com")
        inactive.is_active = False
        _make_user(db, lab, UserRole.TECH, "tech2@test.com")
        _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        _make_user(db, other_lab, UserRole.LAB_ADMIN, "admin@other.com")
        db.commit()

        _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1)
        assert sorted(e.to for e in sent) == sorted([admin_user.email, supervisor.email])
        assert "Tech requested 1" in sent[0].html

    def test_demo_lab_orders_send_no_email(self, client, db, lab, tech, tech_headers, auth_headers, antibody, sent):
        lab.is_demo = True
        db.commit()
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        client.post(f"/api/orders/{order['id']}/approve", headers=auth_headers)
        assert sent == []

    def test_status_changes_email_requester(self, client, db, lab, tech, tech_headers, auth_headers, antibody, sent):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=2).json()
        sent.clear()
        client.post(f"/api/orders/{order['id']}/approve", headers=auth_headers)
        client.post(f"/api/orders/{order['id']}/order", json={"expected_date": "2026-12-20"}, headers=auth_headers)
        assert [e.to for e in sent] == [tech.email, tech.email]
        assert sent[0].subject == "LabAid: your order for CD3-FITC was approved"
        assert sent[1].subject == "LabAid: your order for CD3-FITC was placed"
        assert "Expected 2026-12-20" in sent[1].html

        sent.clear()
        lot = _make_lot(db, lab, antibody)
        client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert sent == []

    def test_no_email_when_status_unchanged(self, client, tech_headers, antibody, sent):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        sent.clear()
        client.patch(f"/api/orders/{order['id']}", json={"notes": "Any brand"}, headers=tech_headers)
        assert sent == []

    def test_auto_approved_order_from_tech_tells_approvers(self, client, db, lab, admin_user, tech_headers, antibody, sent):
        lab.settings = {"order_approval_required": False}
        db.commit()
        _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1)
        assert [e.to for e in sent] == [admin_user.email]
        assert "ready to order" in sent[0].html

    def test_approver_own_order_sends_nothing(self, client, admin_user, auth_headers, antibody, sent):
        _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1)
        assert sent == []

    def test_user_text_is_escaped_in_body_not_subject(self, client, db, lab, admin_user, tech, tech_headers, sent):
        tech.full_name = "<b>Tech</b>"
        db.commit()
        _request(client, tech_headers, item_name="CD4 & <script>x</script>", quantity=1)
        assert "<script>" not in sent[0].html
        assert "&lt;script&gt;" in sent[0].html
        assert "&lt;b&gt;Tech&lt;/b&gt;" in sent[0].html
        assert sent[0].subject == "LabAid: order request for CD4 & <script>x</script>"

    @pytest.mark.parametrize("action,body,status", [
        ("reject", {"rejection_note": "<img src=x onerror=alert(1)>"}, "rejected"),
        ("cancel", {"cancel_note": "<img src=x onerror=alert(1)>"}, "cancelled"),
    ])
    def test_reason_is_escaped(self, client, tech, tech_headers, auth_headers, antibody, sent, action, body, status):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        sent.clear()
        client.post(f"/api/orders/{order['id']}/{action}", json=body, headers=auth_headers)
        assert [e.to for e in sent] == [tech.email]
        assert status in sent[0].subject
        assert "<img src=x" not in sent[0].html
        assert "Reason: &lt;img src=x onerror=alert(1)&gt;" in sent[0].html


def _receive_into(client, headers, order, lot, quantity):
    """Receive part of an order into a lot and return the new receipt's id."""
    res = client.post(f"/api/orders/{order.id}/receive", json={"lot_id": str(lot.id), "quantity": quantity}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["receipts"][-1]["id"]


def _undo_receipt(client, headers, order, receipt_id):
    """Undo one receipt on an order through the API."""
    return client.delete(f"/api/orders/{order.id}/receipts/{receipt_id}", headers=headers)


class TestUndoReceipt:
    """Undoing a delivery that was counted toward the wrong order."""

    @pytest.fixture()
    def ordered(self, db, lab, admin_user, antibody):
        """An order placed for 3 vials, nothing received yet."""
        return _make_order(
            db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id, quantity=3,
            ordered_at=datetime.now(timezone.utc),
        )


    def test_undo_reopens_a_completed_order(self, client, db, lab, antibody, ordered, tech_headers, sent):
        lot = _make_lot(db, lab, antibody)
        receipt_id = _receive_into(client, tech_headers, ordered, lot, 3)
        sent.clear()

        res = _undo_receipt(client, tech_headers, ordered, receipt_id)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "ordered"
        assert body["quantity_received"] == 0
        assert body["receipts"] == []
        db.refresh(ordered)
        assert ordered.received_at is None
        assert db.query(ReagentOrderReceipt).count() == 0
        assert sent == []

        audit = db.query(AuditLog).filter(AuditLog.action == "reagent_order.receipt_undone").one()
        assert audit.entity_id == ordered.id
        assert audit.note == "3 from lot LOT-001 no longer counted (0/3)"


    def test_undo_of_a_never_ordered_order_returns_to_approved(self, client, db, lab, admin_user, antibody, tech_headers):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.APPROVED, antibody_id=antibody.id, quantity=1)
        receipt_id = _receive_into(client, tech_headers, order, _make_lot(db, lab, antibody), 1)
        assert _undo_receipt(client, tech_headers, order, receipt_id).json()["status"] == "approved"


    def test_undo_one_of_two_partial_deliveries(self, client, db, lab, antibody, ordered, tech_headers):
        lot = _make_lot(db, lab, antibody)
        first = _receive_into(client, tech_headers, ordered, lot, 1)
        _receive_into(client, tech_headers, ordered, lot, 1)
        body = _undo_receipt(client, tech_headers, ordered, first).json()
        assert body["status"] == "ordered"
        assert body["quantity_received"] == 1
        assert len(body["receipts"]) == 1


    def test_another_tech_cannot_undo_receipt(self, client, db, lab, antibody, ordered, tech_headers):
        receipt_id = _receive_into(client, tech_headers, ordered, _make_lot(db, lab, antibody), 1)
        other = _make_user(db, lab, UserRole.TECH, "tech2@test.com")
        assert _undo_receipt(client, _headers(other), ordered, receipt_id).status_code == 403
        db.refresh(ordered)
        assert ordered.quantity_received == 1


    def test_supervisor_can_undo_a_techs_receipt(self, client, db, lab, antibody, ordered, tech_headers):
        receipt_id = _receive_into(client, tech_headers, ordered, _make_lot(db, lab, antibody), 1)
        supervisor = _make_user(db, lab, UserRole.SUPERVISOR, "sup@test.com")
        assert _undo_receipt(client, _headers(supervisor), ordered, receipt_id).status_code == 200


    def test_read_only_cannot_undo_receipt(self, client, db, lab, antibody, ordered, tech_headers):
        receipt_id = _receive_into(client, tech_headers, ordered, _make_lot(db, lab, antibody), 1)
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        assert _undo_receipt(client, _headers(viewer), ordered, receipt_id).status_code == 403


    def test_other_lab_cannot_undo_receipt(self, client, db, lab, antibody, ordered, tech_headers, other_tech):
        receipt_id = _receive_into(client, tech_headers, ordered, _make_lot(db, lab, antibody), 1)
        assert _undo_receipt(client, _headers(other_tech), ordered, receipt_id).status_code == 404
        db.refresh(ordered)
        assert ordered.quantity_received == 1


    def test_receipt_must_belong_to_the_order(self, client, db, lab, admin_user, antibody, ordered, tech_headers):
        other_order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id, quantity=3)
        receipt_id = _receive_into(client, tech_headers, other_order, _make_lot(db, lab, antibody), 1)
        assert _undo_receipt(client, tech_headers, ordered, receipt_id).status_code == 404
        db.refresh(other_order)
        assert other_order.quantity_received == 1


    def test_cancelled_order_cannot_be_changed(self, client, db, lab, antibody, ordered, tech_headers):
        receipt_id = _receive_into(client, tech_headers, ordered, _make_lot(db, lab, antibody), 1)
        ordered.status = ReagentOrderStatus.CANCELLED
        db.commit()
        assert _undo_receipt(client, tech_headers, ordered, receipt_id).status_code == 400


class TestLabDeletion:
    """Orders reference lots, antibodies and users, so lab deletion and demo resets must remove them first.

    The lab deletion code uses raw SQL with Postgres-only functions and string UUIDs that match nothing
    on SQLite, so these tests record the statements in order and check the order rows are really gone.
    """

    @pytest.fixture()
    def executed(self, db, monkeypatch):
        """Record every SQL statement in order. The Postgres-only cleanup calls are stubbed
        out because SQLite can't run them.
        """
        statements = []
        real_execute = db.execute

        def execute(statement, *args, **kwargs):
            sql = " ".join(str(statement).split())
            statements.append(sql)
            if "now()" in sql or "wipe_demo_audit_logs" in sql:
                return MagicMock()
            return real_execute(statement, *args, **kwargs)

        monkeypatch.setattr(db, "execute", execute)
        return statements

    def _received_order(self, db, lab, user, antibody):
        """A fully received order with a receipt and a document, so every order table has a row to delete."""
        order = _make_order(db, lab, user, ReagentOrderStatus.RECEIVED, antibody_id=antibody.id, quantity=1, quantity_received=1)
        db.add(ReagentOrderReceipt(order_id=order.id, lot_id=_make_lot(db, lab, antibody).id, quantity=1, received_by=user.id))
        db.add(ReagentOrderDocument(order_id=order.id, lab_id=lab.id, user_id=user.id, file_path="x", file_name="slip.pdf"))
        db.commit()
        return order

    @pytest.fixture()
    def other_lab_order(self, db, other_lab, other_tech):
        """A received order in another lab, which deleting this lab must leave alone."""
        other_ab = Antibody(id=uuid.uuid4(), lab_id=other_lab.id, target="CD4", designation=Designation.RUO)
        db.add(other_ab)
        db.commit()
        return self._received_order(db, other_lab, other_tech, other_ab)

    def _assert_orders_deleted_first(self, db, executed, other_lab_order):
        """Check only the other lab's order rows remain, and that receipts and documents
        were deleted before orders, and orders before lots and reagents, as the foreign keys
        require.
        """
        assert [o.id for o in db.query(ReagentOrder).all()] == [other_lab_order.id]
        assert [r.order_id for r in db.query(ReagentOrderReceipt).all()] == [other_lab_order.id]
        assert [d.order_id for d in db.query(ReagentOrderDocument).all()] == [other_lab_order.id]

        def first(prefix):
            return next(i for i, sql in enumerate(executed) if sql.startswith(prefix))

        orders_deleted = first("DELETE FROM reagent_orders")
        assert first("DELETE FROM reagent_order_receipts") < orders_deleted
        assert first("DELETE FROM reagent_order_documents") < orders_deleted
        for table in ("lots", "antibodies"):
            assert orders_deleted < first(f"DELETE FROM {table} ")

    def test_soft_delete_lab_removes_orders(self, db, lab, admin_user, antibody, other_lab_order, executed):
        from app.routers.labs import _soft_delete_lab

        self._received_order(db, lab, admin_user, antibody)
        _soft_delete_lab(db, lab)
        self._assert_orders_deleted_first(db, executed, other_lab_order)

    def test_demo_wipe_removes_orders(self, db, lab, admin_user, antibody, other_lab_order, executed):
        from app.services.demo_service import wipe_demo_lab

        lab.is_demo = True
        db.commit()
        self._received_order(db, lab, admin_user, antibody)
        wipe_demo_lab(db, lab)
        self._assert_orders_deleted_first(db, executed, other_lab_order)
        users_deleted = next(i for i, sql in enumerate(executed) if sql.startswith("DELETE FROM users"))
        assert executed.index(next(sql for sql in executed if sql.startswith("DELETE FROM reagent_orders"))) < users_deleted


def _deliver(client, headers, order, **body):
    """Receive a delivery straight into inventory from the order."""
    return client.post(f"/api/orders/{order.id}/deliveries", json=body, headers=headers)


class TestReceiveDelivery:
    """Receiving an order's vials straight into inventory from the order itself."""

    @pytest.fixture()
    def ordered(self, db, lab, admin_user, antibody):
        """An order placed for 3 vials, nothing received yet."""
        return _make_order(
            db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id, quantity=3,
            ordered_at=datetime.now(timezone.utc),
        )

    def _sealed_vials(self, db, lot_id):
        """The sealed vials now in a lot."""
        return db.query(Vial).filter(Vial.lot_id == lot_id, Vial.status == VialStatus.SEALED).all()

    def test_received_vials_land_in_inventory(self, client, db, lab, antibody, ordered, tech_headers):
        res = _deliver(client, tech_headers, ordered, quantity=3, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "received"
        assert data["quantity_received"] == 3
        assert data["receipts"][0]["lot_number"] == "NEW-1"

        lot = db.query(Lot).filter(Lot.lab_id == lab.id, Lot.lot_number == "NEW-1").one()
        assert lot.antibody_id == antibody.id
        assert str(lot.expiration_date) == "2027-06-30"
        vials = self._sealed_vials(db, lot.id)
        assert len(vials) == 3 and all(v.lab_id == lab.id for v in vials)
        assert sealed_stock(db, antibody) == 3

        actions = {a.action for a in db.query(AuditLog).filter(AuditLog.lab_id == lab.id).all()}
        assert {"lot.created", "vial.received", "reagent_order.received"} <= actions

    def test_partial_delivery_keeps_order_open(self, client, db, lab, antibody, ordered, tech_headers):
        res = _deliver(client, tech_headers, ordered, quantity=1, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.json()["status"] == "ordered"
        assert res.json()["quantity_received"] == 1

    def test_same_lot_number_reuses_the_lot(self, client, db, lab, antibody, ordered, tech_headers):
        existing = _make_lot(db, lab, antibody, "LOT-001")
        res = _deliver(client, tech_headers, ordered, quantity=2, lot_number=" LOT-001 ")
        assert res.status_code == 200, res.text
        assert db.query(Lot).filter(Lot.lab_id == lab.id, Lot.lot_number == "LOT-001").count() == 1
        assert len(self._sealed_vials(db, existing.id)) == 2

    def test_existing_lot_by_id(self, client, db, lab, antibody, ordered, tech_headers):
        lot = _make_lot(db, lab, antibody)
        res = _deliver(client, tech_headers, ordered, quantity=2, lot_id=str(lot.id))
        assert res.status_code == 200, res.text
        assert len(self._sealed_vials(db, lot.id)) == 2

    def test_new_lot_needs_expiry_or_no_expiry_flag(self, client, db, lab, antibody, ordered, tech_headers):
        res = _deliver(client, tech_headers, ordered, quantity=1, lot_number="NEW-1")
        assert res.status_code == 400
        assert db.query(Lot).filter(Lot.lot_number == "NEW-1").count() == 0
        res = _deliver(client, tech_headers, ordered, quantity=1, lot_number="NEW-1", no_expiration_date=True)
        assert res.status_code == 200, res.text

    def test_needs_a_lot(self, client, ordered, tech_headers):
        assert _deliver(client, tech_headers, ordered, quantity=1).status_code == 422

    def test_capped_at_outstanding(self, client, db, lab, antibody, ordered, tech_headers):
        res = _deliver(client, tech_headers, ordered, quantity=4, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.status_code == 400
        assert db.query(Lot).filter(Lot.lot_number == "NEW-1").count() == 0

    def test_failure_after_lot_creation_saves_nothing(self, client, db, lab, antibody, ordered, tech_headers):
        res = _deliver(
            client, tech_headers, ordered, quantity=1, lot_number="NEW-1", expiration_date="2027-06-30",
            storage_unit_id=str(uuid.uuid4()),
        )
        assert res.status_code == 404
        db.rollback()  # the real session is closed after the request, which rolls back
        assert db.query(Lot).filter(Lot.lot_number == "NEW-1").count() == 0
        db.refresh(ordered)
        assert ordered.quantity_received == 0

    def test_cannot_receive_unapproved_request(self, client, db, lab, tech, antibody, tech_headers):
        order = _make_order(db, lab, tech, ReagentOrderStatus.REQUESTED, antibody_id=antibody.id)
        res = _deliver(client, tech_headers, order, quantity=1, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.status_code == 400
        assert db.query(Vial).count() == 0

    def test_read_only_cannot_receive(self, client, db, lab, ordered):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        res = _deliver(client, _headers(viewer), ordered, quantity=1, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.status_code == 403
        assert db.query(Vial).count() == 0

    def test_other_labs_order_not_found(self, client, db, ordered, other_tech):
        res = _deliver(client, _headers(other_tech), ordered, quantity=1, lot_number="NEW-1", expiration_date="2027-06-30")
        assert res.status_code == 404
        assert db.query(Vial).count() == 0

    def test_other_labs_lot_refused(self, client, db, ordered, tech_headers, other_lab):
        foreign_ab = Antibody(id=uuid.uuid4(), lab_id=other_lab.id, target="CD3", designation=Designation.RUO)
        db.add(foreign_ab)
        db.commit()
        foreign_lot = _make_lot(db, other_lab, foreign_ab)
        res = _deliver(client, tech_headers, ordered, quantity=1, lot_id=str(foreign_lot.id))
        assert res.status_code == 404
        assert db.query(Vial).count() == 0

    def test_lot_of_another_antibody_refused(self, client, db, lab, ordered, tech_headers):
        other_ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD8", designation=Designation.RUO)
        db.add(other_ab)
        db.commit()
        res = _deliver(client, tech_headers, ordered, quantity=1, lot_id=str(_make_lot(db, lab, other_ab).id))
        assert res.status_code == 400

    def test_free_text_order_needs_and_links_an_antibody(self, client, db, lab, admin_user, antibody, tech_headers):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, quantity=1)
        body = {"quantity": 1, "lot_number": "NEW-1", "expiration_date": "2027-06-30"}
        assert _deliver(client, tech_headers, order, **body).status_code == 400
        res = _deliver(client, tech_headers, order, antibody_id=str(antibody.id), **body)
        assert res.status_code == 200, res.text
        assert res.json()["antibody_id"] == str(antibody.id)

    def test_free_text_order_refuses_other_labs_antibody(self, client, db, lab, admin_user, tech_headers, other_lab):
        foreign_ab = Antibody(id=uuid.uuid4(), lab_id=other_lab.id, target="CD3", designation=Designation.RUO)
        db.add(foreign_ab)
        db.commit()
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, quantity=1)
        res = _deliver(
            client, tech_headers, order, antibody_id=str(foreign_ab.id),
            quantity=1, lot_number="NEW-1", expiration_date="2027-06-30",
        )
        assert res.status_code == 404
        assert db.query(Lot).filter(Lot.lot_number == "NEW-1").count() == 0


class TestOrderInOneStep:
    """Recording an order as placed when it's created, and placing a request directly."""

    def test_approver_records_order_as_placed(self, client, db, auth_headers, antibody):
        res = _request(
            client, auth_headers, antibody_id=str(antibody.id), quantity=3,
            mark_ordered=True, po_number=" PO-9 ", vendor_order_number="SO-1", expected_date="2026-12-20",
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "ordered"
        assert data["po_number"] == "PO-9"
        assert data["vendor_order_number"] == "SO-1"
        assert data["expected_date"] == "2026-12-20"
        assert data["ordered_by_name"] == "Test Admin"
        assert set(_audit_by_action(db, data["id"])) == {
            "reagent_order.requested", "reagent_order.approved", "reagent_order.ordered",
        }

    def test_tech_cannot_record_placed_when_lab_requires_approval(self, client, db, tech_headers, antibody):
        res = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1, mark_ordered=True)
        assert res.status_code == 403
        assert db.query(ReagentOrder).count() == 0

    def test_tech_can_record_placed_when_approval_is_off(self, client, db, lab, tech_headers, antibody):
        lab.settings = {"order_approval_required": False}
        db.commit()
        res = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1, mark_ordered=True)
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "ordered"

    def test_tech_can_place_approved_order_when_approval_is_off(self, client, db, lab, tech, tech_headers, antibody):
        lab.settings = {"order_approval_required": False}
        db.commit()
        order = _make_order(db, lab, tech, ReagentOrderStatus.APPROVED, antibody_id=antibody.id)
        res = client.post(f"/api/orders/{order.id}/order", json={"po_number": "PO-1"}, headers=tech_headers)
        assert res.status_code == 200, res.text
        assert res.json()["status"] == "ordered"

    def test_approver_places_a_request_directly(self, client, db, lab, tech, auth_headers, antibody):
        order = _make_order(db, lab, tech, ReagentOrderStatus.REQUESTED, antibody_id=antibody.id)
        res = client.post(f"/api/orders/{order.id}/order", json={"expected_date": "2026-12-20"}, headers=auth_headers)
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "ordered"
        assert data["approved_by_name"] == "Test Admin"
        assert {"reagent_order.approved", "reagent_order.ordered"} <= set(_audit_by_action(db, order.id))

    def test_tech_cannot_place_a_request_even_with_approval_off(self, client, db, lab, tech, tech_headers, antibody):
        lab.settings = {"order_approval_required": False}
        db.commit()
        order = _make_order(db, lab, tech, ReagentOrderStatus.REQUESTED, antibody_id=antibody.id)
        res = client.post(f"/api/orders/{order.id}/order", json={}, headers=tech_headers)
        assert res.status_code == 403
        db.refresh(order)
        assert order.status == ReagentOrderStatus.REQUESTED

    def test_other_labs_request_cannot_be_placed(self, client, db, auth_headers, other_lab, other_tech):
        order = _make_order(db, other_lab, other_tech, ReagentOrderStatus.REQUESTED)
        res = client.post(f"/api/orders/{order.id}/order", json={}, headers=auth_headers)
        assert res.status_code == 404
        db.refresh(order)
        assert order.status == ReagentOrderStatus.REQUESTED

    def test_cannot_place_a_received_order(self, client, db, lab, admin_user, auth_headers):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.RECEIVED)
        assert client.post(f"/api/orders/{order.id}/order", json={}, headers=auth_headers).status_code == 400


NEW_REAGENT = {"target": "CD123", "fluorochrome": "BV421", "clone": "6H6", "vendor": "BioLegend",
               "catalog_number": "306018", "designation": "ruo", "low_stock_threshold": 2, "reorder_quantity": 3}


class TestNewReagentWithOrder:
    """A reagent added while ordering is a normal inventory reagent."""

    def test_tech_adds_new_reagent_with_request(self, client, db, lab, tech, tech_headers):
        res = _request(client, tech_headers, new_antibody=NEW_REAGENT, quantity=2)
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["status"] == "requested"
        ab = db.query(Antibody).filter(Antibody.id == uuid.UUID(data["antibody_id"])).one()
        assert data["vendor"] == ab.vendor and data["catalog_number"] == "306018"
        assert ab.lab_id == lab.id and ab.is_active and ab.target == "CD123"
        created = db.query(AuditLog).filter(AuditLog.entity_id == ab.id, AuditLog.action == "antibody.created").one()
        assert created.user_id == tech.id

        listed = client.get("/api/antibodies/", headers=tech_headers).json()
        assert ab.id in {uuid.UUID(a["id"]) for a in listed}
        # No vials yet, so it sits below its reorder point like any other reagent.
        low = client.get("/api/antibodies/low-stock", headers=tech_headers).json()
        assert str(ab.id) in {a["id"] for a in low}

    def test_new_reagent_can_be_received_into_inventory(self, client, db, lab, auth_headers):
        order = _request(client, auth_headers, new_antibody=NEW_REAGENT, quantity=2, mark_ordered=True).json()
        res = client.post(
            f"/api/orders/{order['id']}/deliveries",
            json={"quantity": 2, "lot_number": "B1", "expiration_date": "2027-03-01"},
            headers=auth_headers,
        )
        assert res.status_code == 200, res.text
        ab = db.query(Antibody).filter(Antibody.id == uuid.UUID(order["antibody_id"])).one()
        assert sealed_stock(db, ab) == 2

    def test_cannot_pick_and_add_a_reagent_at_once(self, client, tech_headers, antibody):
        res = _request(client, tech_headers, antibody_id=str(antibody.id), new_antibody=NEW_REAGENT, quantity=1)
        assert res.status_code == 422

    def test_invalid_new_reagent_refused(self, client, db, tech_headers):
        res = _request(client, tech_headers, new_antibody={"designation": "ruo"}, quantity=1)
        assert res.status_code == 422
        assert db.query(Antibody).count() == 0

    def test_read_only_cannot_add_reagent(self, client, db, lab):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        res = _request(client, _headers(viewer), new_antibody=NEW_REAGENT, quantity=1)
        assert res.status_code == 403
        assert db.query(Antibody).count() == 0

    def test_refused_placement_adds_no_reagent(self, client, db, tech_headers):
        res = _request(client, tech_headers, new_antibody=NEW_REAGENT, quantity=1, mark_ordered=True)
        assert res.status_code == 403
        assert db.query(Antibody).count() == 0


class TestRefusedNewReagentIsArchived:
    """A reagent added with an order is archived when that order is rejected or cancelled before anything arrived."""

    def _new_reagent_request(self, client, tech_headers):
        """A tech's request that adds a new reagent; returns the order and the new reagent's id."""
        order = _request(client, tech_headers, new_antibody=NEW_REAGENT, quantity=1).json()
        return order, uuid.UUID(order["antibody_id"])

    def test_rejection_archives_it(self, client, db, tech_headers, auth_headers):
        order, ab_id = self._new_reagent_request(client, tech_headers)
        client.post(f"/api/orders/{order['id']}/reject", json={"rejection_note": "Use CD123 PE"}, headers=auth_headers)
        ab = db.query(Antibody).filter(Antibody.id == ab_id).one()
        assert ab.is_active is False
        archived = db.query(AuditLog).filter(AuditLog.entity_id == ab_id, AuditLog.action == "antibody.archived").one()
        assert "rejected" in archived.note
        listed = client.get("/api/antibodies/", headers=tech_headers).json()
        assert str(ab_id) not in {a["id"] for a in listed}

    def test_cancelling_own_request_archives_it(self, client, db, tech_headers):
        order, ab_id = self._new_reagent_request(client, tech_headers)
        client.post(f"/api/orders/{order['id']}/cancel", json={}, headers=tech_headers)
        assert db.query(Antibody).filter(Antibody.id == ab_id).one().is_active is False

    def test_kept_when_it_has_lots(self, client, db, lab, tech_headers, auth_headers):
        order, ab_id = self._new_reagent_request(client, tech_headers)
        _make_lot(db, lab, db.query(Antibody).filter(Antibody.id == ab_id).one())
        client.post(f"/api/orders/{order['id']}/reject", json={"rejection_note": "No"}, headers=auth_headers)
        assert db.query(Antibody).filter(Antibody.id == ab_id).one().is_active is True

    def test_kept_when_another_order_is_open(self, client, db, tech_headers, auth_headers):
        order, ab_id = self._new_reagent_request(client, tech_headers)
        _request(client, tech_headers, antibody_id=str(ab_id), quantity=1)
        client.post(f"/api/orders/{order['id']}/reject", json={"rejection_note": "Duplicate"}, headers=auth_headers)
        assert db.query(Antibody).filter(Antibody.id == ab_id).one().is_active is True

    def test_existing_reagent_never_archived(self, client, db, tech_headers, auth_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        client.post(f"/api/orders/{order['id']}/reject", json={"rejection_note": "No"}, headers=auth_headers)
        db.refresh(antibody)
        assert antibody.is_active is True


class TestDeliveryIntoUnusableLot:
    """A delivery can't be received into a lot that is archived, failed QC or expired."""
    @pytest.mark.parametrize("change", [
        {"is_archived": True},
        {"qc_status": QCStatus.FAILED},
        {"expiration_date": date(2020, 1, 1)},
    ])
    def test_refused(self, client, db, lab, admin_user, antibody, tech_headers, change):
        order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id)
        lot = _make_lot(db, lab, antibody, "OLD-1")
        for field, value in change.items():
            setattr(lot, field, value)
        db.commit()
        for body in ({"lot_id": str(lot.id)}, {"lot_number": "OLD-1"}):
            res = client.post(f"/api/orders/{order.id}/deliveries", json={"quantity": 1, **body}, headers=tech_headers)
            assert res.status_code == 400, res.text
            assert "OLD-1" in res.json()["detail"]
        assert db.query(Vial).count() == 0


def _upload(client, headers, order_id, name="slip.pdf", doc_type="packing_slip", content=b"%PDF-1.4 slip"):
    """Attach a document to an order through the API."""
    return client.post(
        f"/api/orders/{order_id}/documents",
        files={"file": (name, io.BytesIO(content), "application/pdf")},
        data={"doc_type": doc_type},
        headers=headers,
    )


class TestOrderDocuments:
    """Packing slips, invoices and COAs kept with an order."""

    @pytest.fixture()
    def order(self, db, lab, admin_user, antibody):
        """A placed order to attach documents to."""
        return _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=antibody.id)

    def test_tech_uploads_and_everyone_sees_it(self, client, db, lab, order, tech, tech_headers):
        res = _upload(client, tech_headers, order.id)
        assert res.status_code == 200, res.text
        doc = res.json()
        assert doc["doc_type"] == "packing_slip" and doc["uploaded_by_name"] == tech.full_name

        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        listed = client.get(f"/api/orders/{order.id}/documents", headers=_headers(viewer)).json()
        assert [d["id"] for d in listed] == [doc["id"]]
        download = client.get(f"/api/orders/documents/{doc['id']}", headers=_headers(viewer))
        assert download.status_code == 200 and download.content == b"%PDF-1.4 slip"
        assert client.get("/api/orders/", headers=tech_headers).json()[0]["document_count"] == 1

        audit = db.query(AuditLog).filter(AuditLog.entity_id == order.id, AuditLog.action == "reagent_order.document_uploaded").one()
        assert audit.user_id == tech.id and "slip.pdf" in audit.note

    def test_read_only_cannot_upload(self, client, db, lab, order):
        viewer = _make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com")
        assert _upload(client, _headers(viewer), order.id).status_code == 403
        assert db.query(ReagentOrderDocument).count() == 0

    def test_unknown_type_and_bad_file_refused(self, client, db, order, tech_headers):
        assert _upload(client, tech_headers, order.id, doc_type="selfie").status_code == 422
        res = client.post(
            f"/api/orders/{order.id}/documents",
            files={"file": ("run.exe", io.BytesIO(b"MZ"), "application/x-msdownload")},
            headers=tech_headers,
        )
        assert res.status_code == 400
        assert db.query(ReagentOrderDocument).count() == 0

    def test_other_lab_cannot_see_upload_or_open(self, client, db, order, tech_headers, other_tech):
        doc_id = _upload(client, tech_headers, order.id).json()["id"]
        other = _headers(other_tech)
        assert client.get(f"/api/orders/{order.id}/documents", headers=other).status_code == 404
        assert _upload(client, other, order.id).status_code == 404
        assert client.get(f"/api/orders/documents/{doc_id}", headers=other).status_code == 404
        assert client.delete(f"/api/orders/documents/{doc_id}", headers=other).status_code == 404
        assert db.query(ReagentOrderDocument).filter(ReagentOrderDocument.is_deleted.is_(True)).count() == 0

    def test_uploader_deletes_and_it_disappears(self, client, db, order, tech, tech_headers):
        doc_id = _upload(client, tech_headers, order.id).json()["id"]
        assert client.delete(f"/api/orders/documents/{doc_id}", headers=tech_headers).status_code == 200
        assert client.get(f"/api/orders/{order.id}/documents", headers=tech_headers).json() == []
        assert client.get(f"/api/orders/documents/{doc_id}", headers=tech_headers).status_code == 404
        row = db.query(ReagentOrderDocument).one()
        assert row.is_deleted and row.deleted_by == tech.id
        assert db.query(AuditLog).filter(AuditLog.action == "reagent_order.document_deleted").count() == 1

    def test_another_tech_cannot_delete(self, client, db, lab, order, tech_headers):
        doc_id = _upload(client, tech_headers, order.id).json()["id"]
        other = _make_user(db, lab, UserRole.TECH, "tech2@test.com")
        assert client.delete(f"/api/orders/documents/{doc_id}", headers=_headers(other)).status_code == 403
        assert db.query(ReagentOrderDocument).one().is_deleted is False

    def test_supervisor_can_delete_a_techs_upload(self, client, order, tech_headers, auth_headers):
        doc_id = _upload(client, tech_headers, order.id).json()["id"]
        assert client.delete(f"/api/orders/documents/{doc_id}", headers=auth_headers).status_code == 200


class TestOrdersReport:
    """The Orders report in the Reports tab: filters, lab scoping, roles and safe CSV."""

    def _items(self, client, headers, query=""):
        """The item names the Orders report preview returns for a query, sorted."""
        res = client.get(f"/api/reports/orders/preview{query}", headers=headers)
        assert res.status_code == 200, res.text
        return sorted(r["item"] for r in res.json()["rows"])

    def test_date_to_is_exclusive_like_the_month_picker(self, client, db, lab, admin_user, auth_headers):
        for name, created in [
            ("Feb 28 late", _utc(2026, 2, 28, 23, 59, 59)),
            ("Mar 1 start", _utc(2026, 3, 1, 0, 0, 0)),
            ("Mar 31 late", _utc(2026, 3, 31, 23, 59, 59)),
            ("Apr 1 start", _utc(2026, 4, 1, 0, 0, 0)),
        ]:
            _make_order(db, lab, admin_user, item_name=name, created_at=created)
        assert self._items(client, auth_headers, "?date_from=2026-03-01&date_to=2026-04-01") == ["Mar 1 start", "Mar 31 late"]

    def test_filters_by_vendor_status_and_antibody(self, client, db, lab, admin_user, auth_headers, antibody):
        _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, item_name="Tubes", vendor="Corning")
        _make_order(db, lab, admin_user, ReagentOrderStatus.RECEIVED, item_name="Beads", vendor="corning")
        _make_order(db, lab, admin_user, ReagentOrderStatus.CANCELLED, antibody_id=antibody.id, vendor="BioLegend")

        assert self._items(client, auth_headers, "?vendor=CORNING") == ["Beads", "Tubes"]
        assert self._items(client, auth_headers, "?status=open") == ["Tubes"]
        assert self._items(client, auth_headers, "?status=received") == ["Beads"]
        assert self._items(client, auth_headers, f"?antibody_id={antibody.id}") == ["CD3-FITC"]

    def test_unknown_status_is_refused(self, client, auth_headers):
        assert client.get("/api/reports/orders/preview?status=lost", headers=auth_headers).status_code == 400

    def test_excludes_other_labs(self, client, db, lab, admin_user, auth_headers, other_lab, other_tech):
        _make_order(db, lab, admin_user, item_name="Ours")
        _make_order(db, other_lab, other_tech, item_name="Theirs")
        assert self._items(client, auth_headers) == ["Ours"]
        assert self._items(client, _headers(other_tech)) == ["Theirs"]

    def test_read_only_can_run_it(self, client, db, lab, admin_user):
        _make_order(db, lab, admin_user, item_name="Ours")
        viewer = _headers(_make_user(db, lab, UserRole.READ_ONLY, "viewer@test.com"))
        assert self._items(client, viewer) == ["Ours"]
        assert client.get("/api/reports/orders/pdf", headers=viewer).status_code == 200

    def test_csv_lists_lots_and_neutralizes_formulas(self, client, db, lab, admin_user, auth_headers, antibody):
        order = _make_order(
            db, lab, admin_user, ReagentOrderStatus.ORDERED, item_name="=cmd|' /C calc'!A0", vendor="+Acme",
            po_number="PO-7", quantity=2,
        )
        db.add(ReagentOrderReceipt(order_id=order.id, lot_id=_make_lot(db, lab, antibody, "SX-1").id, quantity=1, received_by=admin_user.id))
        db.commit()

        res = client.get("/api/reports/orders/csv", headers=auth_headers)
        assert res.status_code == 200
        assert "Orders_AllAntibodies" in res.headers["content-disposition"]
        rows = _csv_rows(res)
        header_idx = next(i for i, r in enumerate(rows) if r[:2] == ["Requested", "Item"])
        row = dict(zip(rows[header_idx], rows[header_idx + 1]))
        assert row["Item"] == "'=cmd|' /C calc'!A0"
        assert row["Vendor"] == "'+Acme"
        assert row["PO #"] == "PO-7"
        assert row["Lots"] == "SX-1"
