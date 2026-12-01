"""Integration tests for reagent ordering endpoints."""

import uuid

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
    User,
    UserRole,
)


def _headers(user):
    token = create_access_token({
        "sub": str(user.id),
        "lab_id": str(user.lab_id),
        "role": user.role.value,
    })
    return {"Authorization": f"Bearer {token}"}


def _make_user(db, lab, role, email):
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
    return _make_user(db, lab, UserRole.TECH, "tech@test.com")


@pytest.fixture()
def tech_headers(tech):
    return _headers(tech)


@pytest.fixture()
def antibody(db, lab):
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
    return client.post("/api/orders/", json=body, headers=headers)


class TestCreateOrder:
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

    def test_other_tech_cannot_edit(self, client, db, lab, tech_headers, antibody):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1).json()
        other = _make_user(db, lab, UserRole.TECH, "other@test.com")
        res = client.patch(f"/api/orders/{order['id']}", json={"quantity": 9}, headers=_headers(other))
        assert res.status_code == 403


class TestListing:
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


class TestExports:
    def test_purchasing_list_groups_approved_orders_by_vendor(self, client, db, lab, auth_headers, antibody):
        _request(client, auth_headers, item_name="Tubes", vendor="Corning", quantity=10, unit_price="4.50")
        _request(client, auth_headers, antibody_id=str(antibody.id), quantity=2, unit_price="185")
        placed = _request(client, auth_headers, item_name="Beads", vendor="Abcam", quantity=1).json()
        client.post(f"/api/orders/{placed['id']}/order", json={}, headers=auth_headers)

        res = client.get("/api/orders/purchasing-list.csv", headers=auth_headers)
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/csv")
        lines = res.text.strip().splitlines()
        assert lines[0].startswith("Vendor,Catalog #,Item")
        assert lines[1].startswith("BioLegend,300406,CD3-FITC,2,185.00,370.00")
        assert lines[2].startswith("Corning,,Tubes,10,4.50,45.00")
        assert len(lines) == 3

    def test_order_history_includes_delivery_days(self, client, db, lab, auth_headers, antibody):
        order = _request(client, auth_headers, antibody_id=str(antibody.id), quantity=1).json()
        client.post(f"/api/orders/{order['id']}/order", json={"po_number": "PO-9"}, headers=auth_headers)
        lot = _make_lot(db, lab, antibody)
        client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)

        res = client.get("/api/orders/history.csv", headers=auth_headers)
        row = res.text.strip().splitlines()[1].split(",")
        assert row[1] == "CD3-FITC"
        assert row[9] == "received"
        assert row[12] == "PO-9"
        assert row[14] == "0"

    def test_exports_need_approver(self, client, tech_headers):
        assert client.get("/api/orders/purchasing-list.csv", headers=tech_headers).status_code == 403
        assert client.get("/api/orders/history.csv", headers=tech_headers).status_code == 403


class TestNotifications:
    @pytest.fixture()
    def sent(self, monkeypatch):
        captured = []
        monkeypatch.setattr("app.routers.orders.send_order_emails", lambda emails: captured.extend(emails))
        return captured

    def test_request_emails_approvers_not_requester(self, client, admin_user, tech, tech_headers, antibody, sent):
        _request(client, tech_headers, antibody_id=str(antibody.id), quantity=1)
        assert [e.to for e in sent] == [admin_user.email]
        assert "Tech requested 1" in sent[0].html

    def test_status_changes_email_requester(self, client, db, lab, tech, tech_headers, auth_headers, antibody, sent):
        order = _request(client, tech_headers, antibody_id=str(antibody.id), quantity=2).json()
        sent.clear()
        client.post(f"/api/orders/{order['id']}/approve", headers=auth_headers)
        client.post(f"/api/orders/{order['id']}/order", json={"expected_date": "2026-12-20"}, headers=auth_headers)
        assert [e.to for e in sent] == [tech.email, tech.email]
        assert "approved" in sent[0].subject
        assert "Expected 2026-12-20" in sent[1].html

        sent.clear()
        lot = _make_lot(db, lab, antibody)
        client.post(f"/api/orders/{order['id']}/receive", json={"lot_id": str(lot.id), "quantity": 1}, headers=auth_headers)
        assert sent == []

    def test_user_text_is_escaped(self, client, admin_user, tech_headers, sent):
        _request(client, tech_headers, item_name="<script>x</script>", quantity=1)
        assert "<script>" not in sent[0].html
        assert "&lt;script&gt;" in sent[0].html
