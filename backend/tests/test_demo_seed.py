"""The seeded demo lab's orders agree with its stock.

A visitor who sees a low-stock antibody on the dashboard must find its order
on the Orders page, and the order history must point at real received lots.
"""

import uuid

import pytest

from app.core.security import hash_password
from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    ReagentOrder,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    SupplyMovement,
    User,
    UserRole,
    Vial,
)
from app.services.demo_service import seed_demo_lab
from app.services import supply_service
from app.services.order_service import OPEN_STATUSES, sealed_stock


@pytest.fixture()
def seeded(db, monkeypatch):
    monkeypatch.setattr("app.services.demo_service.object_storage.upload", lambda *a, **k: None)
    lab = Lab(id=uuid.uuid4(), name="Demo Lab 1", is_active=True, is_demo=True, settings={})
    db.add(lab)
    db.flush()
    user = User(
        id=uuid.uuid4(), lab_id=lab.id, email="demo-1@demo.labaid.io",
        hashed_password=hash_password("x"), full_name="Demo User", role=UserRole.LAB_ADMIN,
    )
    db.add(user)
    db.flush()
    seed_demo_lab(db, lab, user)
    db.commit()
    return lab


def _orders(db, lab, *statuses):
    return db.query(ReagentOrder).filter(ReagentOrder.lab_id == lab.id, ReagentOrder.status.in_(statuses)).all()


def test_every_low_stock_antibody_has_an_open_order(db, seeded):
    antibodies = db.query(Antibody).filter(Antibody.lab_id == seeded.id).all()
    low = {ab.id for ab in antibodies if sealed_stock(db, ab) < ab.low_stock_threshold}
    assert low, "the demo should show at least one low-stock antibody"

    open_orders = _orders(db, seeded, *OPEN_STATUSES)

    assert {o.antibody_id for o in open_orders} == low
    assert len(open_orders) == len(low)


def test_open_orders_have_audit_history(db, seeded):
    for order in _orders(db, seeded, *OPEN_STATUSES):
        actions = {a for (a,) in db.query(AuditLog.action).filter(AuditLog.entity_id == order.id)}
        assert "reagent_order.flagged_low_stock" in actions
        if order.status != ReagentOrderStatus.REQUESTED:
            assert {"reagent_order.approved", "reagent_order.ordered"} <= actions
            assert order.po_number and order.expected_date


def test_received_orders_match_their_lots(db, seeded):
    received = _orders(db, seeded, ReagentOrderStatus.RECEIVED)
    antibodies = db.query(Antibody).filter(Antibody.lab_id == seeded.id).all()
    assert {o.antibody_id for o in received} == {ab.id for ab in antibodies}

    for order in received:
        (receipt,) = db.query(ReagentOrderReceipt).filter(ReagentOrderReceipt.order_id == order.id).all()
        lot = db.get(Lot, receipt.lot_id)
        assert lot.lab_id == seeded.id and lot.antibody_id == order.antibody_id
        assert receipt.quantity == order.quantity == order.quantity_received
        assert db.query(Vial).filter(Vial.lot_id == lot.id).count() == order.quantity


def test_demo_supplies_have_counts_history_and_a_low_item(db, seeded):
    supplies = supply_service.list_supplies(db, seeded.id)
    assert len(supplies) >= 5
    rows = supply_service.to_out(db, supplies)
    assert any(r.is_low for r in rows), "a visitor should see a supply running low"
    assert any(r.expired_quantity > 0 for r in rows), "and an expired lot to discard"
    used = db.query(SupplyMovement).filter(SupplyMovement.lab_id == seeded.id, SupplyMovement.kind == "used").count()
    assert used > 0

