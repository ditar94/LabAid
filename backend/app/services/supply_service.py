"""General lab supplies: catalog items, stock on hand, and every stock change.

Supplies are counted in the unit techs use (a box). Receiving can be entered
in the purchase pack (a case) and is converted here, so stock, low-stock
amounts and usage are always in one unit.

Stock lives in batches. A supply that tracks expiry keeps one batch per lot,
expired batches stop counting as stock, and use draws from the batch that
expires first. Any other supply keeps one batch with no lot. Each change adds
a ``SupplyMovement`` (for usage history) and an audit entry.
"""
import re
from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app.models.models import (
    Lab,
    ReagentOrder,
    ReagentOrderStatus,
    Supply,
    SupplyBatch,
    SupplyMovement,
    SupplyMovementKind,
    User,
)
from app.schemas.schemas import (
    SupplyBatchOut,
    SupplyCountEntry,
    SupplyCreate,
    SupplyDiscard,
    SupplyMovementOut,
    SupplyOut,
    SupplyReceive,
    SupplyUpdate,
    SupplyUse,
)
from app.services.audit import is_support, log_audit
from app.services.stock_levels import check_max_stock, is_overstocked

# Fields a PATCH may not clear, because the stock math depends on them.
_REQUIRED_FIELDS = ("name", "unit_name", "units_per_package", "tracks_expiry")


def pluralize(unit: str, count: int) -> str:
    """'box' -> 'boxes', 'bottle' -> 'bottles'; unchanged for one. Matches the frontend's utils/stock."""
    if count == 1:
        return unit
    if re.search(r"(s|x|z|ch|sh)$", unit, re.I):
        return f"{unit}es"
    if re.search(r"[^aeiou]y$", unit, re.I):
        return f"{unit[:-1]}ies"
    return f"{unit}s"


def supplies_enabled(lab: Lab | None) -> bool:
    """Supplies are on unless the lab switched them off in Settings."""
    return not lab or (lab.settings or {}).get("supplies_enabled") is not False


def _today() -> date:
    """Today's date in UTC, the day expiry is judged against."""
    return datetime.now(timezone.utc).date()


def _is_expired(batch: SupplyBatch, today: date) -> bool:
    """Whether a batch is past its expiry. A batch with no date never expires; one expiring
    today still counts as usable.
    """
    return batch.expiration_date is not None and batch.expiration_date < today


def _use_order(batch: SupplyBatch):
    """Soonest expiry first, undated lots after dated ones, then oldest received."""
    return (
        batch.expiration_date is None,
        batch.expiration_date or date.max,
        batch.received_at or datetime.min.replace(tzinfo=timezone.utc),
    )


def on_hand(supply: Supply, today: date | None = None) -> int:
    """Usable units: everything on the shelf that hasn't expired."""
    today = today or _today()
    return sum(b.quantity for b in supply.batches if not _is_expired(b, today))


def snapshot_supply(supply: Supply) -> dict:
    """Audit snapshot of a supply, with its usable stock at that moment."""
    return {
        "id": str(supply.id),
        "name": supply.name,
        "category": supply.category,
        "vendor": supply.vendor,
        "catalog_number": supply.catalog_number,
        "barcode": supply.barcode,
        "location": supply.location,
        "unit_name": supply.unit_name,
        "package_name": supply.package_name,
        "units_per_package": supply.units_per_package,
        "low_stock_threshold": supply.low_stock_threshold,
        "reorder_quantity": supply.reorder_quantity,
        "max_stock": supply.max_stock,
        "tracks_expiry": supply.tracks_expiry,
        "notes": supply.notes,
        "is_active": supply.is_active,
        "on_hand": on_hand(supply),
    }


def _audit(db: Session, user: User, supply: Supply, action: str, before: dict | None, note: str | None = None):
    """Write an audit row for a supply change, with before and after snapshots including stock on hand."""
    log_audit(
        db,
        lab_id=supply.lab_id,
        user_id=user.id,
        action=action,
        entity_type="supply",
        entity_id=supply.id,
        before_state=before,
        after_state=snapshot_supply(supply),
        note=note,
        is_support_action=is_support(user),
    )


def _move(db: Session, user: User, supply: Supply, batch: SupplyBatch | None,
          kind: SupplyMovementKind, quantity: int, note: str | None) -> None:
    """Record one stock change in the supply's movement history, which feeds the usage
    history and usage reports.
    """
    db.add(SupplyMovement(
        lab_id=supply.lab_id,
        supply_id=supply.id,
        batch_id=batch.id if batch else None,
        kind=kind.value,
        quantity=quantity,
        note=note,
        user_id=user.id,
    ))


# ── Reads ──────────────────────────────────────────────────────────────────


def get_supply(db: Session, lab_id: UUID, supply_id: UUID, for_update: bool = False) -> Supply:
    """Load a lab's supply with its batches.

    Stock changes pass ``for_update`` to lock the supply row first, so two techs
    using the same item at once can't both read the old count and overwrite
    each other. The batches load after the lock, so they're current.
    """
    q = (
        db.query(Supply)
        .options(selectinload(Supply.batches))
        .filter(Supply.id == supply_id, Supply.lab_id == lab_id)
    )
    if for_update:
        q = q.with_for_update(of=Supply).populate_existing()
    supply = q.first()
    if not supply:
        raise HTTPException(status_code=404, detail="Supply not found")
    return supply


def _last_counted(db: Session, lab_id: UUID, supply_ids: list[UUID]) -> dict[UUID, datetime]:
    """When each supply was last physically counted, for the "last counted" note on the Supplies page."""
    if not supply_ids:
        return {}
    rows = (
        db.query(SupplyMovement.supply_id, func.max(SupplyMovement.created_at))
        .filter(
            SupplyMovement.lab_id == lab_id,
            SupplyMovement.supply_id.in_(supply_ids),
            SupplyMovement.kind == SupplyMovementKind.COUNTED.value,
        )
        .group_by(SupplyMovement.supply_id)
        .all()
    )
    return dict(rows)


# Open orders, by how far along they are, for the "Requested" / "On Order" tag.
# Open order statuses, least to most advanced. A supply shows the furthest-along
# open order, so "Ordered" wins over a second, newer request.
_OPEN_ORDER_PROGRESS = (
    ReagentOrderStatus.REQUESTED,
    ReagentOrderStatus.APPROVED,
    ReagentOrderStatus.BACKORDERED,
    ReagentOrderStatus.ORDERED,
)


def _open_orders(db: Session, lab_id: UUID, supply_ids: list[UUID]) -> dict[UUID, ReagentOrderStatus]:
    """The furthest-along open order status for each supply, for the Requested / On order
    tag on the Supplies page.
    """
    if not supply_ids:
        return {}
    rows = (
        db.query(ReagentOrder.supply_id, ReagentOrder.status)
        .filter(
            ReagentOrder.lab_id == lab_id,
            ReagentOrder.supply_id.in_(supply_ids),
            ReagentOrder.status.in_(_OPEN_ORDER_PROGRESS),
        )
        .all()
    )
    furthest: dict[UUID, ReagentOrderStatus] = {}
    for supply_id, status in rows:
        current = furthest.get(supply_id)
        if current is None or _OPEN_ORDER_PROGRESS.index(status) > _OPEN_ORDER_PROGRESS.index(current):
            furthest[supply_id] = status
    return furthest


def to_out(db: Session, supplies: list[Supply]) -> list[SupplyOut]:
    """Build API rows with stock totals and the batches still on the shelf."""
    today = _today()
    if not supplies:
        return []
    lab_id = supplies[0].lab_id
    counted = _last_counted(db, lab_id, [s.id for s in supplies])
    orders = _open_orders(db, lab_id, [s.id for s in supplies])
    result = []
    for s in supplies:
        stocked = sorted((b for b in s.batches if b.quantity > 0), key=_use_order)
        usable = on_hand(s, today)
        out = SupplyOut.model_validate(s)
        out.on_hand = usable
        out.expired_quantity = sum(b.quantity for b in stocked if _is_expired(b, today))
        out.is_low = s.low_stock_threshold is not None and usable < s.low_stock_threshold
        out.is_over = is_overstocked(usable, s.max_stock)
        out.last_counted_at = counted.get(s.id)
        out.open_order = orders.get(s.id)
        out.batches = [
            SupplyBatchOut(
                id=b.id,
                lot_number=b.lot_number,
                expiration_date=b.expiration_date,
                quantity=b.quantity,
                received_at=b.received_at,
                is_expired=_is_expired(b, today),
            )
            for b in stocked
        ]
        result.append(out)
    return result


def list_supplies(db: Session, lab_id: UUID, include_inactive: bool = False) -> list[Supply]:
    """The lab's supplies sorted by name, ignoring case; archived ones only when asked for."""
    q = db.query(Supply).options(selectinload(Supply.batches)).filter(Supply.lab_id == lab_id)
    if not include_inactive:
        q = q.filter(Supply.is_active.is_(True))
    return q.order_by(func.lower(Supply.name)).all()


def list_movements(db: Session, supply: Supply, limit: int) -> list[SupplyMovementOut]:
    """A supply's most recent stock changes, newest first, with who made each one and which lot it touched."""
    rows = (
        db.query(SupplyMovement)
        .options(selectinload(SupplyMovement.user))
        .filter(SupplyMovement.lab_id == supply.lab_id, SupplyMovement.supply_id == supply.id)
        .order_by(SupplyMovement.created_at.desc())
        .limit(limit)
        .all()
    )
    lots = {b.id: b.lot_number for b in supply.batches}
    return [
        SupplyMovementOut(
            id=m.id,
            kind=m.kind,
            quantity=m.quantity,
            note=m.note,
            lot_number=lots.get(m.batch_id),
            user_name=m.user.full_name if m.user else None,
            created_at=m.created_at,
        )
        for m in rows
    ]


def count_sheet_rows(db: Session, lab_id: UUID) -> list[dict]:
    """One row per supply (or per lot for expiry-tracked ones), grouped by shelf.

    The sheet lists every active supply, even with nothing on the shelf, so a
    tech can record stock the system doesn't know about.
    """
    today = _today()
    rows = []
    for s in list_supplies(db, lab_id):
        stocked = sorted((b for b in s.batches if b.quantity > 0), key=_use_order)
        base = {
            "location": s.location or "No location set",
            "name": s.name,
            "catalog_number": s.catalog_number or "",
            "unit_name": s.unit_name,
        }
        if s.tracks_expiry and stocked:
            for b in stocked:
                lot = b.lot_number or ""
                if b.expiration_date:
                    lot = f"{lot} exp {b.expiration_date.isoformat()}".strip()
                    if _is_expired(b, today):
                        lot += " (expired)"
                rows.append({**base, "lot": lot, "expected": b.quantity})
        else:
            rows.append({**base, "lot": "", "expected": sum(b.quantity for b in stocked)})
    rows.sort(key=lambda r: (r["location"] == "No location set", r["location"].lower(), r["name"].lower()))
    return rows


# ── Catalog changes ────────────────────────────────────────────────────────


def canonical_location(db: Session, lab_id: UUID, location: str | None, exclude_id: UUID | None = None) -> str | None:
    """The lab's saved spelling of a location, so "fridge 2 " files under "Fridge 2".

    Locations match ignoring case and extra spaces. A new location keeps the
    spelling it was typed with (spaces tidied). ``exclude_id`` leaves out the
    supply being edited, so fixing the case of a location only it uses sticks.
    """
    cleaned = " ".join((location or "").split())
    if not cleaned:
        return None
    q = db.query(Supply.location).filter(Supply.lab_id == lab_id, func.lower(Supply.location) == cleaned.lower())
    if exclude_id is not None:
        q = q.filter(Supply.id != exclude_id)
    existing = q.order_by(Supply.created_at).first()
    return existing[0] if existing else cleaned


def create_supply(db: Session, user: User, body: SupplyCreate) -> Supply:
    """Add a supply to the lab's catalog with no stock. The location is matched to the lab's
    existing spelling so the same shelf isn't listed twice.
    """
    values = body.model_dump()
    check_max_stock(values["low_stock_threshold"], values["max_stock"])
    values["location"] = canonical_location(db, user.lab_id, values.get("location"))
    supply = Supply(lab_id=user.lab_id, **values)
    db.add(supply)
    db.flush()
    _audit(db, user, supply, "supply.created", None)
    return supply


def update_supply(db: Session, user: User, supply: Supply, body: SupplyUpdate) -> Supply:
    """Edit a supply's details.

    Refuses to blank the fields the stock math needs. Turning off expiry tracking is only
    allowed while at most one lot has stock, and that lot then becomes the supply's single
    undated batch so its stock keeps counting. Changing the maximum resets the overstock
    alert so the next digest reports against the new limit.
    """
    changes = body.model_dump(exclude_unset=True)
    for field in _REQUIRED_FIELDS:
        if field in changes and changes[field] is None:
            raise HTTPException(status_code=422, detail=f"{field.replace('_', ' ').capitalize()} can't be blank")
    stopping_tracking = changes.get("tracks_expiry") is False and supply.tracks_expiry
    stocked = [b for b in supply.batches if b.quantity > 0]
    if stopping_tracking and len(stocked) > 1:
        raise HTTPException(
            status_code=409,
            detail="This supply has stock in several lots. Use up or discard all but one lot before turning off expiry tracking.",
        )
    check_max_stock(
        changes.get("low_stock_threshold", supply.low_stock_threshold), changes.get("max_stock", supply.max_stock)
    )
    if changes.get("max_stock", supply.max_stock) != supply.max_stock:
        supply.overstock_alert_sent_at = None  # report against the new maximum in the next digest
    if "location" in changes:
        changes["location"] = canonical_location(db, supply.lab_id, changes["location"], exclude_id=supply.id)
    before = snapshot_supply(supply)
    for field, value in changes.items():
        setattr(supply, field, value)
    if stopping_tracking and stocked:
        # The remaining lot becomes the supply's single lot-less batch, so its
        # stock keeps counting instead of dropping out when the old date passes.
        stocked[0].lot_number = None
        stocked[0].expiration_date = None
    _audit(db, user, supply, "supply.updated", before)
    return supply


def set_active(db: Session, user: User, supply: Supply, active: bool) -> Supply:
    """Archive or restore a supply. Archived supplies keep their history but are hidden from
    the list and can't take stock changes.
    """
    before = snapshot_supply(supply)
    supply.is_active = active
    _audit(db, user, supply, "supply.restored" if active else "supply.archived", before)
    return supply


# ── Stock changes ──────────────────────────────────────────────────────────


def _require_active(supply: Supply):
    """Refuse (409) a stock change on an archived supply."""
    if not supply.is_active:
        raise HTTPException(status_code=409, detail="This supply is archived. Restore it first.")


def _single_batch(db: Session, supply: Supply) -> SupplyBatch:
    """The one lot-less batch an untracked supply keeps, created on first need."""
    for b in supply.batches:
        if b.lot_number is None and b.expiration_date is None:
            return b
    batch = SupplyBatch(lab_id=supply.lab_id, supply_id=supply.id, quantity=0)
    db.add(batch)
    supply.batches.append(batch)
    db.flush()
    return batch


def _get_batch(supply: Supply, batch_id: UUID) -> SupplyBatch:
    """Find one of this supply's lots by id, or 404, so a request can't touch another supply's batch."""
    for b in supply.batches:
        if b.id == batch_id:
            return b
    raise HTTPException(status_code=404, detail="Lot not found for this supply")


def receive(db: Session, user: User, supply: Supply, body: SupplyReceive) -> Supply:
    """Receive stock from the Receive button, converting cases to boxes when the tech
    entered purchase packs.
    """
    units = body.quantity * (supply.units_per_package if body.in_packages else 1)
    receive_units(
        db, user, supply, units, body.lot_number, body.expiration_date, body.no_expiration_date, body.note,
    )
    return supply


def receive_units(
    db: Session, user: User, supply: Supply, units: int, lot_number: str | None,
    expiration_date: date | None, no_expiration_date: bool, note: str | None,
) -> SupplyBatch:
    """Add units to the shelf and return the batch they went into.

    An expiry-tracked supply needs a lot number and an expiry (or "No expiry
    printed"); a lot already on hand with the same number and expiry is topped
    up rather than split. Shared by the Receive button and order deliveries.
    """
    _require_active(supply)
    if supply.tracks_expiry:
        lot = (lot_number or "").strip()
        if not lot:
            raise HTTPException(status_code=422, detail="Enter the lot number. This supply tracks lots and expiry.")
        if expiration_date is None and not no_expiration_date:
            raise HTTPException(
                status_code=422,
                detail="Enter the expiration date, or tick \"No expiry printed\".",
            )
        batch = next(
            (b for b in supply.batches if b.lot_number == lot and b.expiration_date == expiration_date),
            None,
        )
        if batch is None:
            batch = SupplyBatch(
                lab_id=supply.lab_id, supply_id=supply.id, lot_number=lot,
                expiration_date=expiration_date, quantity=0,
            )
            db.add(batch)
            supply.batches.append(batch)
            db.flush()
    else:
        batch = _single_batch(db, supply)
    before = snapshot_supply(supply)
    batch.quantity += units
    _move(db, user, supply, batch, SupplyMovementKind.RECEIVED, units, note)
    if supply.tracks_expiry and no_expiration_date:
        note = "; ".join(filter(None, ["No expiry printed", note]))
    _audit(db, user, supply, "supply.received", before, note)
    return batch


def use(db: Session, user: User, supply: Supply, body: SupplyUse) -> Supply:
    """Take units off the shelf, soonest-expiring lot first unless one is chosen."""
    _require_active(supply)
    today = _today()
    if body.batch_id:
        batch = _get_batch(supply, body.batch_id)
        if _is_expired(batch, today):
            raise HTTPException(
                status_code=409,
                detail=f"Lot {batch.lot_number} expired on {batch.expiration_date.isoformat()}. Discard it instead of using it.",
            )
        sources = [batch]
    else:
        sources = sorted(
            (b for b in supply.batches if b.quantity > 0 and not _is_expired(b, today)),
            key=_use_order,
        )
    available = sum(b.quantity for b in sources)
    if body.quantity > available:
        raise HTTPException(
            status_code=409,
            detail=f"Only {available} on hand. Do a stock count if the shelf has more.",
        )
    before = snapshot_supply(supply)
    remaining = body.quantity
    for batch in sources:
        if remaining == 0:
            break
        taken = min(batch.quantity, remaining)
        batch.quantity -= taken
        remaining -= taken
        _move(db, user, supply, batch, SupplyMovementKind.USED, -taken, body.note)
    _audit(db, user, supply, "supply.used", before, body.note)
    return supply


def discard(db: Session, user: User, supply: Supply, body: SupplyDiscard) -> Supply:
    """Throw out units from one lot. Allowed on archived supplies, so leftover stock can be cleared."""
    batch = _get_batch(supply, body.batch_id)
    quantity = batch.quantity if body.quantity is None else body.quantity
    if quantity > batch.quantity:
        raise HTTPException(status_code=409, detail=f"That lot only has {batch.quantity} left")
    before = snapshot_supply(supply)
    batch.quantity -= quantity
    _move(db, user, supply, batch, SupplyMovementKind.DISCARDED, -quantity, body.reason)
    _audit(db, user, supply, "supply.discarded", before, body.reason)
    return supply


def record_counts(db: Session, user: User, lab_id: UUID, entries: list[SupplyCountEntry], note: str | None) -> list[Supply]:
    """Apply a shelf count: set each supply (or lot) to what was counted.

    Every entry is recorded, even when the count matches, so the list can show
    when each item was last counted.
    """
    touched: dict[UUID, Supply] = {}
    befores: dict[UUID, dict] = {}
    # Lock supplies in a fixed order so two overlapping counts can't deadlock.
    for entry in sorted(entries, key=lambda e: str(e.supply_id)):
        supply = touched.get(entry.supply_id) or get_supply(db, lab_id, entry.supply_id, for_update=True)
        _require_active(supply)
        if supply.id not in befores:
            befores[supply.id] = snapshot_supply(supply)
            touched[supply.id] = supply
        if entry.batch_id:
            batch = _get_batch(supply, entry.batch_id)
        elif supply.tracks_expiry:
            raise HTTPException(
                status_code=422,
                detail=f"{supply.name} tracks lots. Count each lot, or receive new lots with their expiry.",
            )
        else:
            batch = _single_batch(db, supply)
        delta = entry.counted - batch.quantity
        batch.quantity = entry.counted
        _move(db, user, supply, batch, SupplyMovementKind.COUNTED, delta, note)
    for supply_id, supply in touched.items():
        _audit(db, user, supply, "supply.counted", befores[supply_id], note)
    return list(touched.values())


def delete_lab_supplies(db: Session, lab_id: UUID) -> None:
    """Hard-delete a lab's supplies. Run before deleting the lab's users, which movements reference."""
    db.query(SupplyMovement).filter(SupplyMovement.lab_id == lab_id).delete(synchronize_session=False)
    db.query(SupplyBatch).filter(SupplyBatch.lab_id == lab_id).delete(synchronize_session=False)
    db.query(Supply).filter(Supply.lab_id == lab_id).delete(synchronize_session=False)
