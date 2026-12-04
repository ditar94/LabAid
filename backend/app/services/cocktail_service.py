"""Cocktail lots: antibody mixes a lab prepares in-house from a recipe.

A recipe lists its components and a shelf life. Each prepared batch is a
cocktail lot that records which antibody lot went into each component, so
a problem with one vendor lot can be traced to every cocktail made from it.
A lot can be renewed (fresh expiry, QC reset) up to the recipe's
``max_renewals``, stored in one storage cell, and depleted.

These functions write an audit entry but don't commit. The routers commit
after each call.
"""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.models import (
    CocktailLot,
    CocktailLotSource,
    CocktailLotStatus,
    CocktailRecipe,
    Lot,
    QCStatus,
    StorageCell,
    StorageUnit,
    Vial,
)
from app.services.audit import log_audit


def _snapshot_cocktail_lot(lot: CocktailLot) -> dict:
    """Audit snapshot of a cocktail batch. Same as ``audit.snapshot_cocktail_lot`` plus the
    test count, which logging tests on a batch changes.
    """
    return {
        "id": str(lot.id),
        "lot_number": lot.lot_number,
        "recipe_id": str(lot.recipe_id),
        "expiration_date": str(lot.expiration_date) if lot.expiration_date else None,
        "status": lot.status.value if lot.status else None,
        "qc_status": lot.qc_status.value if lot.qc_status else None,
        "renewal_count": lot.renewal_count,
        "is_archived": lot.is_archived,
        "location_cell_id": str(lot.location_cell_id) if lot.location_cell_id else None,
        "test_count": lot.test_count,
    }


def _earliest_expiring(lots: list[Lot]) -> Lot | None:
    """The source lot that expires first, or None if none has an expiry."""
    dated = [lot for lot in lots if lot.expiration_date]
    return min(dated, key=lambda lot: lot.expiration_date) if dated else None


def create_cocktail_lot(
    db: Session,
    *,
    recipe: CocktailRecipe,
    lot_number: str,
    vendor_barcode: str | None,
    preparation_date: date,
    expiration_date: date | None,
    test_count: int | None = None,
    sources: list[dict],
    user,
    lab_id: UUID,
) -> CocktailLot:
    """Create a cocktail lot and record which antibody lot fed each component.

    Every component that uses an antibody needs a source lot, and each
    source lot must be from this lab, for that component's antibody, not
    failed QC and not expired on the preparation date. A mix can't outlast
    its ingredients: the expiry defaults to the preparation date plus the
    recipe's shelf life, capped at the earliest source lot expiry, and an
    explicit expiry after that date is refused.
    """
    if not recipe.is_active:
        raise HTTPException(status_code=400, detail="Recipe is not active")

    # Build component map for validation
    component_map = {c.id: c for c in recipe.components}

    # Auto-calculate expiration if not provided
    exp = expiration_date or (preparation_date + timedelta(days=recipe.shelf_life_days))

    # Validate every source before writing anything
    sourced_component_ids = {src["component_id"] for src in sources}
    for comp in recipe.components:
        if comp.antibody_id and comp.id not in sourced_component_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Component {comp.id} (antibody) requires a source lot selection",
            )

    source_lots: list[Lot] = []
    for src in sources:
        comp = component_map.get(src["component_id"])
        if not comp:
            raise HTTPException(
                status_code=400,
                detail=f"Component {src['component_id']} does not belong to this recipe",
            )
        # Validate source lot belongs to the correct antibody
        source_lot = db.query(Lot).filter(
            Lot.id == src["source_lot_id"],
            Lot.antibody_id == comp.antibody_id,
            Lot.lab_id == lab_id,
        ).first()
        if not source_lot:
            raise HTTPException(
                status_code=400,
                detail=f"Source lot {src['source_lot_id']} not found or does not match component antibody",
            )
        if source_lot.qc_status == QCStatus.FAILED:
            raise HTTPException(status_code=400, detail=f"Source lot {source_lot.lot_number} failed QC.")
        if source_lot.expiration_date and source_lot.expiration_date < preparation_date:
            raise HTTPException(
                status_code=400,
                detail=f"Source lot {source_lot.lot_number} expired on {source_lot.expiration_date.isoformat()}.",
            )
        source_lots.append(source_lot)

    earliest = _earliest_expiring(source_lots)
    if earliest and exp > earliest.expiration_date:
        if expiration_date:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"The cocktail can't expire after source lot {earliest.lot_number} "
                    f"({earliest.expiration_date.isoformat()})."
                ),
            )
        exp = earliest.expiration_date

    lot = CocktailLot(
        recipe_id=recipe.id,
        lab_id=lab_id,
        lot_number=lot_number,
        vendor_barcode=vendor_barcode or None,
        preparation_date=preparation_date,
        expiration_date=exp,
        test_count=test_count,
        created_by=user.id,
    )
    db.add(lot)
    db.flush()

    # Source traceability records
    for src in sources:
        db.add(CocktailLotSource(
            cocktail_lot_id=lot.id,
            component_id=src["component_id"],
            source_lot_id=src["source_lot_id"],
        ))

    log_audit(
        db,
        lab_id=lab_id,
        user_id=user.id,
        action="cocktail_lot.created",
        entity_type="cocktail_lot",
        entity_id=lot.id,
        after_state=_snapshot_cocktail_lot(lot),
        is_support_action=getattr(user, "_is_impersonating", False),
    )

    return lot


def renew_cocktail_lot(db: Session, *, cocktail_lot: CocktailLot, user) -> CocktailLot:
    """Extend a cocktail lot by one shelf life from today.

    Renewal resets QC to pending and clears the previous approval, so the
    renewed batch gets its own QC sign-off. Refused with 409 once the recipe's ``max_renewals`` is
    reached (a null limit means unlimited renewals), or when a source lot
    has since failed QC or expired. The new expiry is capped at the earliest source lot expiry.
    """
    recipe = db.get(CocktailRecipe, cocktail_lot.recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Recipe not found")

    if recipe.max_renewals is not None and cocktail_lot.renewal_count >= recipe.max_renewals:
        raise HTTPException(
            status_code=409,
            detail=f"Maximum renewals ({recipe.max_renewals}) reached for this cocktail lot",
        )

    source_lots = (
        db.query(Lot)
        .join(CocktailLotSource, CocktailLotSource.source_lot_id == Lot.id)
        .filter(CocktailLotSource.cocktail_lot_id == cocktail_lot.id, Lot.lab_id == cocktail_lot.lab_id)
        .all()
    )
    failed = next((lot for lot in source_lots if lot.qc_status == QCStatus.FAILED), None)
    if failed:
        raise HTTPException(status_code=409, detail=f"Can't renew: source lot {failed.lot_number} failed QC.")
    today = date.today()
    earliest = _earliest_expiring(source_lots)
    if earliest and earliest.expiration_date < today:
        raise HTTPException(
            status_code=409,
            detail=f"Can't renew: source lot {earliest.lot_number} expired on {earliest.expiration_date.isoformat()}.",
        )

    before = _snapshot_cocktail_lot(cocktail_lot)

    new_expiry = today + timedelta(days=recipe.shelf_life_days)
    if earliest:
        new_expiry = min(new_expiry, earliest.expiration_date)
    cocktail_lot.expiration_date = new_expiry
    cocktail_lot.qc_status = QCStatus.PENDING
    cocktail_lot.qc_approved_by = None
    cocktail_lot.qc_approved_at = None
    cocktail_lot.renewal_count += 1
    cocktail_lot.last_renewed_at = datetime.now(timezone.utc)

    log_audit(
        db,
        lab_id=cocktail_lot.lab_id,
        user_id=user.id,
        action="cocktail_lot.renewed",
        entity_type="cocktail_lot",
        entity_id=cocktail_lot.id,
        before_state=before,
        after_state=_snapshot_cocktail_lot(cocktail_lot),
        note=f"Renewal #{cocktail_lot.renewal_count}. New expiration: {cocktail_lot.expiration_date}",
        is_support_action=getattr(user, "_is_impersonating", False),
    )

    return cocktail_lot


def deplete_cocktail_lot(db: Session, *, cocktail_lot: CocktailLot, user) -> CocktailLot:
    """Mark a cocktail lot as used up and free its storage cell."""
    if cocktail_lot.status == CocktailLotStatus.DEPLETED:
        raise HTTPException(status_code=409, detail="Cocktail lot is already depleted")

    before = _snapshot_cocktail_lot(cocktail_lot)
    cocktail_lot.status = CocktailLotStatus.DEPLETED
    # Remove from storage if stored
    if cocktail_lot.location_cell_id:
        cocktail_lot.location_cell_id = None

    log_audit(
        db,
        lab_id=cocktail_lot.lab_id,
        user_id=user.id,
        action="cocktail_lot.depleted",
        entity_type="cocktail_lot",
        entity_id=cocktail_lot.id,
        before_state=before,
        after_state=_snapshot_cocktail_lot(cocktail_lot),
        is_support_action=getattr(user, "_is_impersonating", False),
    )

    return cocktail_lot


def store_cocktail_lot(
    db: Session, *, cocktail_lot: CocktailLot, cell_id: UUID, user
) -> CocktailLot:
    """Put a cocktail lot in a storage cell that belongs to its lab.

    A cell from another lab is treated as missing (404). The cell must not
    hold a vial or another cocktail lot that isn't depleted.
    """
    cell = (
        db.query(StorageCell)
        .join(StorageUnit, StorageCell.storage_unit_id == StorageUnit.id)
        .filter(StorageCell.id == cell_id, StorageUnit.lab_id == cocktail_lot.lab_id)
        .first()
    )
    if not cell:
        raise HTTPException(status_code=404, detail="Storage cell not found")

    # Check cell is not occupied by a vial
    existing_vial = db.query(Vial).filter(
        Vial.location_cell_id == cell_id,
    ).first()
    if existing_vial:
        raise HTTPException(status_code=409, detail="Cell is occupied by a vial")

    # Check cell is not occupied by another active cocktail lot
    existing_cl = db.query(CocktailLot).filter(
        CocktailLot.location_cell_id == cell_id,
        CocktailLot.id != cocktail_lot.id,
        CocktailLot.status != CocktailLotStatus.DEPLETED,
    ).first()
    if existing_cl:
        raise HTTPException(status_code=409, detail="Cell is occupied by another cocktail lot")

    before = _snapshot_cocktail_lot(cocktail_lot)
    cocktail_lot.location_cell_id = cell_id

    log_audit(
        db,
        lab_id=cocktail_lot.lab_id,
        user_id=user.id,
        action="cocktail_lot.stored",
        entity_type="cocktail_lot",
        entity_id=cocktail_lot.id,
        before_state=before,
        after_state=_snapshot_cocktail_lot(cocktail_lot),
        is_support_action=getattr(user, "_is_impersonating", False),
    )

    return cocktail_lot


def unstore_cocktail_lot(db: Session, *, cocktail_lot: CocktailLot, user) -> CocktailLot:
    """Take a cocktail lot out of its storage cell."""
    if not cocktail_lot.location_cell_id:
        raise HTTPException(status_code=409, detail="Cocktail lot is not stored")

    before = _snapshot_cocktail_lot(cocktail_lot)
    cocktail_lot.location_cell_id = None

    log_audit(
        db,
        lab_id=cocktail_lot.lab_id,
        user_id=user.id,
        action="cocktail_lot.unstored",
        entity_type="cocktail_lot",
        entity_id=cocktail_lot.id,
        before_state=before,
        after_state=_snapshot_cocktail_lot(cocktail_lot),
        is_support_action=getattr(user, "_is_impersonating", False),
    )

    return cocktail_lot
