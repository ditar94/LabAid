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
    CocktailLot,
    CocktailLotDocument,
    CocktailRecipe,
    CocktailRecipeComponent,
    Designation,
    Lab,
    Lot,
    LotDocument,
    QCStatus,
    ReagentOrder,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    StorageCell,
    StorageUnit,
    SupplyMovement,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from app.services.demo_service import seed_demo_lab
from app.services import supply_service
from app.services.order_service import OPEN_STATUSES, sealed_stock


@pytest.fixture()
def seeded(db, monkeypatch):
    """A demo lab filled by the demo seeder, with file uploads stubbed out."""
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
    """A lab's orders in any of the given statuses."""
    return db.query(ReagentOrder).filter(ReagentOrder.lab_id == lab.id, ReagentOrder.status.in_(statuses)).all()


def test_every_low_stock_antibody_has_an_open_order(db, seeded):
    antibodies = db.query(Antibody).filter(Antibody.lab_id == seeded.id).all()
    low = {ab.id for ab in antibodies if sealed_stock(db, ab) < ab.low_stock_threshold}
    assert low, "the demo should show at least one low-stock antibody"

    open_orders = [o for o in _orders(db, seeded, *OPEN_STATUSES) if o.antibody_id]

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



def test_demo_has_ivd_kits_with_their_markers(db, seeded):
    kits = (
        db.query(Antibody)
        .filter(Antibody.lab_id == seeded.id, Antibody.designation == Designation.IVD)
        .all()
    )
    assert len(kits) >= 2
    tbnk = next(k for k in kits if k.short_code == "TBNK")
    assert [(c.target, c.fluorochrome) for c in tbnk.components] == [
        ("CD3", "FITC"), ("CD16+CD56", "PE"), ("CD45", "PerCP-Cy5.5"),
        ("CD4", "PE-Cy7"), ("CD19", "APC"), ("CD8", "APC-Cy7"),
    ]
    kit_fridge = db.query(StorageUnit).filter(StorageUnit.lab_id == seeded.id, StorageUnit.name.like("IVD Kit%")).one()
    sealed = (
        db.query(Vial).join(Lot)
        .filter(Lot.antibody_id.in_([k.id for k in kits]), Vial.status == VialStatus.SEALED)
        .all()
    )
    assert sealed and all(db.get(StorageCell, v.location_cell_id).storage_unit_id == kit_fridge.id for v in sealed)


def test_demo_has_cytometer_supplies_and_more_than_one_low(db, seeded):
    rows = supply_service.to_out(db, supply_service.list_supplies(db, seeded.id))
    names = {r.name for r in rows}
    assert {"FACSFlow sheath fluid, 20 L", "Trucount absolute counting tubes"} <= names
    assert sum(r.is_low for r in rows) >= 2


def test_every_low_demo_supply_has_one_open_order(db, seeded):
    rows = supply_service.to_out(db, supply_service.list_supplies(db, seeded.id))
    low = {r.id for r in rows if r.is_low}
    supply_orders = [o for o in _orders(db, seeded, *OPEN_STATUSES) if o.supply_id]
    assert {o.supply_id for o in supply_orders} == low
    assert len(supply_orders) == len(low)
    assert {o.status for o in supply_orders} == {ReagentOrderStatus.REQUESTED, ReagentOrderStatus.ORDERED}
    for o in supply_orders:
        assert o.quantity >= 1
        assert db.query(AuditLog).filter(AuditLog.entity_id == o.id).count() >= 1


def test_every_approved_lot_has_a_qc_document(db, seeded):
    """The demo lab requires a QC document before approval, so every approved lot needs one."""
    lots = db.query(Lot).filter(Lot.lab_id == seeded.id, Lot.qc_status == QCStatus.APPROVED).all()
    assert any(lot.antibody.designation == Designation.IVD for lot in lots)
    lot_ids_with_docs = {
        d.lot_id for d in db.query(LotDocument).filter(
            LotDocument.lab_id == seeded.id, LotDocument.is_qc_document.is_(True),
        )
    }
    assert [lot.lot_number for lot in lots if lot.id not in lot_ids_with_docs] == []


def test_approved_cocktail_lot_has_a_qc_document_uploaded_before_approval(db, seeded):
    cocktail_lots = db.query(CocktailLot).filter(CocktailLot.lab_id == seeded.id).all()
    assert cocktail_lots
    for cl in cocktail_lots:
        assert cl.qc_status == QCStatus.APPROVED
        docs = db.query(CocktailLotDocument).filter(
            CocktailLotDocument.cocktail_lot_id == cl.id,
            CocktailLotDocument.lab_id == seeded.id,
            CocktailLotDocument.is_qc_document.is_(True),
        ).all()
        assert len(docs) == 1
        assert docs[0].created_at <= cl.qc_approved_at
        uploaded = db.query(AuditLog).filter(
            AuditLog.lab_id == seeded.id,
            AuditLog.entity_id == cl.id,
            AuditLog.action == "cocktail_document.uploaded",
        ).count()
        assert uploaded == 1


def test_demo_cocktail_ingredients_are_numbered_from_one(db, seeded):
    """The app numbers recipe ingredients 1, 2, 3 (CocktailsPage saves i + 1), and the
    Prepare Lot form and recipe info show that number. The demo once seeded 0, 1, 2, 3,
    so visitors saw an ingredient numbered 0.
    """
    recipe = db.query(CocktailRecipe).filter(CocktailRecipe.lab_id == seeded.id).one()
    ordinals = sorted(
        c.ordinal for c in db.query(CocktailRecipeComponent).filter(CocktailRecipeComponent.recipe_id == recipe.id)
    )
    assert ordinals == list(range(1, len(ordinals) + 1))
