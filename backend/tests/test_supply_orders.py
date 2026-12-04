"""Ordering supplies: requests, receiving packs into stock, and low-stock flagging."""

import json
import uuid
from datetime import date, timedelta

import pytest

from app.models.models import (
    Antibody,
    AuditLog,
    Designation,
    Lab,
    ReagentOrder,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    Supply,
    SupplyBatch,
    UserRole,
)
from app.services import order_service
from tests.test_orders import _headers, _make_order, _make_user


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture order emails from the supplies and orders routers instead of sending them."""
    captured = []
    for module in ("app.routers.supplies", "app.routers.orders"):
        monkeypatch.setattr(f"{module}.send_order_emails", lambda emails: captured.extend(emails))
    return captured


@pytest.fixture()
def tech_headers(db, lab):
    """Auth headers for a tech in the test lab."""
    return _headers(_make_user(db, lab, UserRole.TECH, "tech@test.com"))


@pytest.fixture()
def other_headers(db):
    """Auth headers for the admin of a second lab."""
    other = Lab(id=uuid.uuid4(), name="Other Lab", is_active=True, settings={})
    db.add(other)
    db.commit()
    return _headers(_make_user(db, other, UserRole.LAB_ADMIN, "other@test.com"))


def _supply(db, lab, *, stock=0, threshold=None, reorder=None, tracks_expiry=False, pack="case", per_pack=10):
    """Add a supply with the given stock, reorder level, order quantity, pack size and expiry tracking."""
    supply = Supply(
        lab_id=lab.id, name="Nitrile gloves, M", vendor="Fisher", catalog_number="19-130",
        unit_name="box", package_name=pack, units_per_package=per_pack,
        low_stock_threshold=threshold, reorder_quantity=reorder, tracks_expiry=tracks_expiry,
    )
    db.add(supply)
    db.flush()
    if stock:
        db.add(SupplyBatch(lab_id=lab.id, supply_id=supply.id, quantity=stock))
    db.commit()
    return supply


def _order(client, headers, supply, quantity=2, **extra):
    """Order a supply through the API and return the order."""
    res = client.post("/api/orders/", json={"supply_id": str(supply.id), "quantity": quantity, **extra}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _deliver(client, headers, order_id, **body):
    """Receive a delivery against a supply order."""
    return client.post(f"/api/orders/{order_id}/deliveries", json=body, headers=headers)


def _open_orders(db, supply):
    """A supply's orders that are still open."""
    return db.query(ReagentOrder).filter(
        ReagentOrder.supply_id == supply.id, ReagentOrder.status.in_(order_service.OPEN_STATUSES),
    ).all()


# ── Requesting ─────────────────────────────────────────────────────────────


def test_order_a_supply_by_the_case(client, db, lab, auth_headers):
    supply = _supply(db, lab)
    out = _order(client, auth_headers, supply)
    assert out["supply_id"] == str(supply.id)
    assert out["supply_label"] == "Nitrile gloves, M"
    assert (out["vendor"], out["catalog_number"]) == ("Fisher", "19-130")
    assert (out["units_per_package"], out["supply_package_name"], out["supply_unit_name"]) == (10, "case", "box")


def test_supply_ordered_by_the_unit_has_no_pack_size(client, db, lab, auth_headers):
    out = _order(client, auth_headers, _supply(db, lab, pack=None, per_pack=1))
    assert out["units_per_package"] is None


def test_cannot_order_another_labs_supply(client, db, lab, other_headers):
    supply = _supply(db, lab)
    res = client.post("/api/orders/", json={"supply_id": str(supply.id), "quantity": 1}, headers=other_headers)
    assert res.status_code == 404
    assert db.query(ReagentOrder).count() == 0


def test_order_is_for_a_supply_or_an_antibody_not_both(client, db, lab, auth_headers):
    supply = _supply(db, lab)
    res = client.post(
        "/api/orders/", json={"supply_id": str(supply.id), "antibody_id": str(uuid.uuid4()), "quantity": 1},
        headers=auth_headers,
    )
    assert res.status_code == 422


# ── Receiving ──────────────────────────────────────────────────────────────


def test_receiving_cases_adds_boxes_to_stock(client, db, lab, auth_headers, tech_headers):
    supply = _supply(db, lab, stock=3)
    order = _order(client, auth_headers, supply, quantity=2)

    res = _deliver(client, tech_headers, order["id"], quantity=1)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"
    assert res.json()["quantity_received"] == 1
    res = _deliver(client, tech_headers, order["id"], quantity=1)
    assert res.json()["status"] == "received"

    db.expire_all()
    assert sum(b.quantity for b in db.get(Supply, supply.id).batches) == 23
    receipts = db.query(ReagentOrderReceipt).all()
    assert len(receipts) == 2 and all(r.supply_batch_id and r.lot_id is None for r in receipts)
    notes = [a.note for a in db.query(AuditLog).filter(AuditLog.action == "reagent_order.received")]
    assert "1 case (10 boxes) received into stock (1/2)" in notes
    assert db.query(AuditLog).filter(AuditLog.action == "supply.received").count() == 2


def test_cannot_receive_more_than_ordered(client, db, lab, auth_headers):
    order = _order(client, auth_headers, _supply(db, lab), quantity=2)
    res = _deliver(client, auth_headers, order["id"], quantity=3)
    assert res.status_code == 400
    assert "2 cases" in res.json()["detail"]


def test_pack_size_is_fixed_when_ordered(client, db, lab, auth_headers):
    supply = _supply(db, lab)
    order = _order(client, auth_headers, supply, quantity=1)
    supply.units_per_package = 12
    db.commit()
    _deliver(client, auth_headers, order["id"], quantity=1)
    db.expire_all()
    assert sum(b.quantity for b in db.get(Supply, supply.id).batches) == 10


def test_tracked_supply_delivery_needs_lot_and_expiry(client, db, lab, auth_headers):
    supply = _supply(db, lab, tracks_expiry=True, pack=None, per_pack=1)
    order = _order(client, auth_headers, supply, quantity=2)
    assert _deliver(client, auth_headers, order["id"], quantity=1).status_code == 422
    expiry = (date.today() + timedelta(days=200)).isoformat()
    res = _deliver(client, auth_headers, order["id"], quantity=2, lot_number="L7", expiration_date=expiry)
    assert res.status_code == 200, res.text
    assert res.json()["receipts"][0]["lot_number"] == "L7"


def test_supply_order_cannot_take_an_antibody_lot(client, db, lab, auth_headers):
    order = _order(client, auth_headers, _supply(db, lab))
    res = client.post(
        f"/api/orders/{order['id']}/receive", json={"lot_id": str(uuid.uuid4()), "quantity": 1}, headers=auth_headers,
    )
    assert res.status_code == 400
    assert "supply" in res.json()["detail"]


def test_antibody_delivery_still_needs_a_lot(client, db, lab, admin_user, auth_headers):
    ab = Antibody(id=uuid.uuid4(), lab_id=lab.id, target="CD3", fluorochrome="FITC", designation=Designation.RUO)
    db.add(ab)
    db.commit()
    order = _make_order(db, lab, admin_user, ReagentOrderStatus.ORDERED, antibody_id=ab.id)
    res = _deliver(client, auth_headers, order.id, quantity=1)
    assert res.status_code == 422
    assert "lot" in res.json()["detail"]


def test_undo_a_supply_receipt(client, db, lab, auth_headers):
    order = _order(client, auth_headers, _supply(db, lab), quantity=1)
    out = _deliver(client, auth_headers, order["id"], quantity=1).json()
    receipt_id = out["receipts"][0]["id"]
    res = client.delete(f"/api/orders/{order['id']}/receipts/{receipt_id}", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"
    note = db.query(AuditLog).filter(AuditLog.action == "reagent_order.receipt_undone").one().note
    assert "supply stock" in note


# ── Low-stock flagging ─────────────────────────────────────────────────────


def test_using_below_reorder_level_requests_an_order(client, db, lab, admin_user, tech_headers, sent):
    supply = _supply(db, lab, stock=6, threshold=6, reorder=3)
    res = client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert res.status_code == 200
    assert res.json()["open_order"] == "requested"

    (order,) = _open_orders(db, supply)
    assert order.quantity == 3
    assert order.units_per_package == 10
    assert order.status == ReagentOrderStatus.REQUESTED
    assert db.query(AuditLog).filter(AuditLog.action == "reagent_order.flagged_low_stock").count() == 1
    assert [e.to for e in sent] == [admin_user.email]
    assert "5 boxes" in sent[0].html and "3 cases" in sent[0].html

    # A second drop doesn't stack another request.
    client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert len(_open_orders(db, supply)) == 1


def test_without_order_quantity_requests_enough_packs_for_the_reorder_level(client, db, lab, tech_headers):
    supply = _supply(db, lab, stock=15, threshold=15)
    client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert _open_orders(db, supply)[0].quantity == 2


def test_count_and_discard_also_flag(client, db, lab, tech_headers):
    counted = _supply(db, lab, stock=8, threshold=5)
    client.post("/api/supplies/count", json={"entries": [{"supply_id": str(counted.id), "counted": 2}]}, headers=tech_headers)
    assert len(_open_orders(db, counted)) == 1

    discarded = _supply(db, lab, stock=8, threshold=5)
    batch_id = str(discarded.batches[0].id)
    client.post(
        f"/api/supplies/{discarded.id}/discard", json={"batch_id": batch_id, "quantity": 4, "reason": "Torn"},
        headers=tech_headers,
    )
    assert len(_open_orders(db, discarded)) == 1


def test_adding_or_editing_a_supply_does_not_flag(client, db, lab, auth_headers):
    res = client.post("/api/supplies/", json={"name": "Tips", "low_stock_threshold": 5}, headers=auth_headers)
    sid = res.json()["id"]
    client.patch(f"/api/supplies/{sid}", json={"low_stock_threshold": 8}, headers=auth_headers)
    assert db.query(ReagentOrder).count() == 0


def test_no_flag_when_the_lab_turned_it_off(client, db, lab, tech_headers):
    lab.settings = {"flag_low_stock": False}
    db.commit()
    supply = _supply(db, lab, stock=6, threshold=6)
    client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert db.query(ReagentOrder).count() == 0


def test_flag_auto_approves_when_the_lab_needs_no_approval(client, db, lab, tech_headers):
    lab.settings = {"order_approval_required": False}
    db.commit()
    supply = _supply(db, lab, stock=6, threshold=6)
    res = client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert _open_orders(db, supply)[0].status == ReagentOrderStatus.APPROVED
    assert res.json()["open_order"] == "approved"


def test_demo_labs_flag_without_email(client, db, lab, tech_headers, sent):
    lab.is_demo = True
    db.commit()
    supply = _supply(db, lab, stock=6, threshold=6)
    client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    assert len(_open_orders(db, supply)) == 1
    assert sent == []


def test_flagging_only_touches_the_users_lab(db, lab, admin_user, other_headers):
    other_lab = db.query(Lab).filter(Lab.name == "Other Lab").one()
    supply = _supply(db, other_lab, stock=1, threshold=5)
    order_service.flag_low_supplies(db, admin_user, [supply.id])
    assert db.query(ReagentOrder).count() == 0


def test_scheduled_check_flags_supplies_that_dropped_through_expiry(db, lab, admin_user):
    supply = _supply(db, lab, tracks_expiry=True, threshold=2, pack=None, per_pack=1)
    db.add(SupplyBatch(
        lab_id=lab.id, supply_id=supply.id, lot_number="OLD", quantity=3,
        expiration_date=date.today() - timedelta(days=1),
    ))
    db.commit()
    order_service.flag_low_stock_all_labs(db)
    (order,) = _open_orders(db, supply)
    assert "scheduled stock check" in db.query(AuditLog).filter(
        AuditLog.action == "reagent_order.flagged_low_stock").one().note

    # A supply with an order since yesterday is left alone on the next run.
    order.status = ReagentOrderStatus.REJECTED
    db.commit()
    order_service.flag_low_stock_all_labs(db)
    assert len(_open_orders(db, supply)) == 0


def test_flagged_order_snapshot_names_the_supply(client, db, lab, tech_headers):
    supply = _supply(db, lab, stock=6, threshold=6)
    client.post(f"/api/supplies/{supply.id}/use", json={"quantity": 1}, headers=tech_headers)
    row = db.query(AuditLog).filter(AuditLog.action == "reagent_order.flagged_low_stock").one()
    assert json.loads(row.after_state)["supply_id"] == str(supply.id)


def test_orders_can_be_listed_for_one_supply(client, db, lab, auth_headers, other_headers):
    gloves = _supply(db, lab)
    tips = _supply(db, lab)
    mine = _order(client, auth_headers, gloves)
    _order(client, auth_headers, tips)
    res = client.get("/api/orders/", params={"supply_id": str(gloves.id), "open_only": True}, headers=auth_headers)
    assert [o["id"] for o in res.json()] == [mine["id"]]
    res = client.get("/api/orders/", params={"supply_id": str(gloves.id)}, headers=other_headers)
    assert res.json() == []


def test_supply_shows_its_furthest_along_open_order(client, db, lab, auth_headers):
    supply = _supply(db, lab)
    _order(client, auth_headers, supply, mark_ordered=True)
    _order(client, auth_headers, supply)
    res = client.get(f"/api/supplies/{supply.id}", headers=auth_headers)
    assert res.json()["open_order"] == "ordered"


def test_no_supply_orders_when_the_lab_turned_supplies_off(client, db, lab, admin_user, auth_headers, sent):
    supply = _supply(db, lab, stock=1, threshold=5)
    lab.settings = {"supplies_enabled": False}
    db.commit()
    res = client.post("/api/orders/", json={"supply_id": str(supply.id), "quantity": 1}, headers=auth_headers)
    assert res.status_code == 403
    order_service.flag_low_supplies(db, admin_user, [supply.id])
    assert _open_orders(db, supply) == []
