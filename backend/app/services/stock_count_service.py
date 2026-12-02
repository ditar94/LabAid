"""Physical stock counts of antibody vials: the count sheet, and applying what was counted.

A count compares the sealed vials on the shelf with LabAid, one row per lot
per storage unit, grouped by unit because that is how a tech walks the
fridges. Entering the counted numbers brings LabAid in line: vials that
weren't found are marked depleted, and extra vials are received into that
unit (or temporary storage). Every counted row writes a ``lot.counted``
audit entry with the expected and counted numbers, even when they match,
so the log shows when each lot was last counted.
"""

from datetime import date, datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.models import Antibody, Lot, StorageCell, StorageUnit, User, Vial, VialStatus
from app.services.audit import is_support, log_audit, snapshot_vial
from app.services.labels import antibody_label
from app.services.report_service import stock_status
from app.services.vial_service import receive_vials

NO_LOCATION = "No location"
SHORTFALL_NOTE = "Stock count: not found on the shelf"


def _sealed_by_unit(db: Session, lab_id: UUID) -> dict[tuple[UUID, UUID | None], list[tuple[Vial, StorageCell | None]]]:
    """This lab's sealed vials keyed by (lot, storage unit), unplaced vials under unit None."""
    rows = (
        db.query(Vial, StorageCell)
        .join(Lot, Lot.id == Vial.lot_id)
        .outerjoin(StorageCell, StorageCell.id == Vial.location_cell_id)
        .filter(Lot.lab_id == lab_id, Vial.status == VialStatus.SEALED)
        .all()
    )
    grouped: dict[tuple[UUID, UUID | None], list[tuple[Vial, StorageCell | None]]] = {}
    for vial, cell in rows:
        grouped.setdefault((vial.lot_id, cell.storage_unit_id if cell else None), []).append((vial, cell))
    return grouped


def count_sheet(db: Session, lab_id: UUID, today: date | None = None) -> list[dict]:
    """One row per lot per storage unit holding its sealed vials, for printing or entering counts.

    Sorted by location (unplaced vials last), then antibody, then earliest
    expiry, so the sheet follows the shelves and FEFO order within them.
    """
    today = today or date.today()
    grouped = _sealed_by_unit(db, lab_id)
    if not grouped:
        return []
    lots = {
        lot.id: lot
        for lot in db.query(Lot).filter(Lot.lab_id == lab_id, Lot.id.in_({lot_id for lot_id, _ in grouped}))
    }
    antibodies = {ab.id: ab for ab in db.query(Antibody).filter(Antibody.lab_id == lab_id)}
    unit_ids = {unit_id for _, unit_id in grouped if unit_id}
    units = {u.id: u.name for u in db.query(StorageUnit).filter(StorageUnit.lab_id == lab_id, StorageUnit.id.in_(unit_ids))}

    rows = []
    for (lot_id, unit_id), vials in grouped.items():
        lot = lots[lot_id]
        ab = antibodies[lot.antibody_id]
        cells = sorted((c.row, c.col, c.label or "") for _, c in vials if c)
        rows.append({
            "lot_id": str(lot_id),
            "storage_unit_id": str(unit_id) if unit_id else None,
            "location": units.get(unit_id, NO_LOCATION),
            "antibody": antibody_label(ab),
            "lot_number": lot.lot_number,
            "expiration": lot.expiration_date.isoformat() if lot.expiration_date else "",
            "status": stock_status(lot, today),
            "cells": ", ".join(label for _, _, label in cells),
            "in_labaid": len(vials),
        })
    rows.sort(key=lambda r: (
        r["location"] == NO_LOCATION, r["location"], r["antibody"],
        r["expiration"] == "", r["expiration"],
    ))
    return rows


def _room_in_unit(db: Session, lab_id: UUID, unit_id: UUID | None) -> int | None:
    """Empty cells in this lab's unit, or None when the unit grows to fit (none or temporary)."""
    if unit_id is None:
        return None
    unit = db.query(StorageUnit).filter(StorageUnit.id == unit_id, StorageUnit.lab_id == lab_id).first()
    if not unit:
        raise HTTPException(status_code=404, detail="Storage unit not found")
    if unit.is_temporary:
        return None
    occupied = db.query(Vial.location_cell_id).filter(Vial.location_cell_id.isnot(None))
    return (
        db.query(StorageCell)
        .filter(StorageCell.storage_unit_id == unit.id, StorageCell.id.notin_(occupied))
        .count()
    )


def apply_counts(db: Session, user: User, entries: list, note: str | None) -> tuple[int, int, set[UUID]]:
    """Bring LabAid in line with counted sealed vials and audit every counted row.

    ``entries`` are (lot_id, storage_unit_id, counted). A shortfall marks
    that many sealed vials in the unit depleted, starting from the last
    cells, since which tube is missing can't be known. Their opened time is
    left blank so usage reports don't count them as used today. A surplus receives
    the extra vials into the unit's empty cells. Extras that don't fit, or
    that were counted with no unit, go to temporary storage, since the count
    must not fail because a box is full: the vials are on the shelf either
    way. Any difference needs a ``note`` giving the reason. Lots left off the
    count are untouched. The whole count saves or fails together. Returns how many rows
    changed, how many vials went to temporary storage, and the antibodies
    whose stock went down, for the caller's low-stock check.
    """
    keys = [(e.lot_id, e.storage_unit_id) for e in entries]
    if len(set(keys)) != len(keys):
        raise HTTPException(status_code=400, detail="Each lot and location can only be counted once.")
    note = (note or "").strip() or None
    grouped = _sealed_by_unit(db, user.lab_id)
    # Every change to stock needs a reason on record, so a skipped shelf can't quietly zero out real vials.
    if not note and any(e.counted != len(grouped.get((e.lot_id, e.storage_unit_id), [])) for e in entries):
        raise HTTPException(status_code=400, detail="Give a reason for the differences before saving.")
    now = datetime.now(timezone.utc)
    changed = 0
    overflow = 0
    lowered: set[UUID] = set()

    for entry in entries:
        lot = db.query(Lot).filter(Lot.id == entry.lot_id, Lot.lab_id == user.lab_id).first()
        if not lot:
            raise HTTPException(status_code=404, detail="Lot not found")
        vials = grouped.get((lot.id, entry.storage_unit_id), [])
        expected = len(vials)
        diff = entry.counted - expected

        if diff < 0:
            # Last cells first; unplaced vials have no position and go first.
            vials.sort(key=lambda vc: (vc[1].row, vc[1].col) if vc[1] else (-1, -1), reverse=True)
            for vial, _ in vials[:-diff]:
                before = snapshot_vial(vial, db=db)
                vial.status = VialStatus.DEPLETED
                vial.depleted_at = now
                vial.depleted_by = user.id
                vial.location_cell_id = None
                log_audit(
                    db, lab_id=user.lab_id, user_id=user.id, action="vial.depleted",
                    entity_type="vial", entity_id=vial.id,
                    before_state=before, after_state=snapshot_vial(vial, db=db), note=SHORTFALL_NOTE,
                    is_support_action=is_support(user),
                )
            lowered.add(lot.antibody_id)
        elif diff > 0:
            room = _room_in_unit(db, user.lab_id, entry.storage_unit_id)
            fits = diff if room is None else min(diff, room)
            if fits:
                receive_vials(
                    db, lot_id=lot.id, quantity=fits, storage_unit_id=entry.storage_unit_id,
                    user=user, commit=False,
                )
            if diff > fits:
                receive_vials(db, lot_id=lot.id, quantity=diff - fits, storage_unit_id=None, user=user, commit=False)
                overflow += diff - fits
        if diff:
            changed += 1

        log_audit(
            db, lab_id=user.lab_id, user_id=user.id, action="lot.counted",
            entity_type="lot", entity_id=lot.id,
            before_state={"sealed": expected, "storage_unit_id": str(entry.storage_unit_id) if entry.storage_unit_id else None},
            after_state={"sealed": entry.counted, "storage_unit_id": str(entry.storage_unit_id) if entry.storage_unit_id else None},
            note=note, is_support_action=is_support(user),
        )

    db.commit()
    return changed, overflow, lowered
