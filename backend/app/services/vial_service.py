"""Vial lifecycle: receiving, opening, depleting, correcting and moving vials.

A vial is one physical tube from a lot. It moves through
SEALED -> OPENED -> DEPLETED. (``VialStatus.ARCHIVED`` exists in the model
but nothing sets it.) While sealed, a vial occupies one storage cell, and
opening it frees the cell. Every change writes an audit entry, and most
functions here commit their own transaction.

Labs with the ``sealed_counts_only`` setting don't track open vials, so
opening one depletes it immediately and writes both audit entries.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.models import (
    Antibody,
    Lab,
    Lot,
    QCStatus,
    StorageCell,
    StorageUnit,
    User,
    Vial,
    VialStatus,
)
from app.services.audit import log_audit, snapshot_vial
from app.services.storage import (
    ensure_temporary_storage_capacity,
    get_temporary_storage,
)


NO_EXPIRATION_NOTE = "No expiration date printed on the vial"


def require_expiration_date(expiration_date: date | None, no_expiration_date: bool) -> None:
    """Refuse a new lot with no expiration date unless the user said none is printed.

    Without a date, expiry can't lower usable stock or warn before a reagent
    goes out of date, so a blank must be a deliberate choice, not a skipped field.
    """
    if expiration_date is None and not no_expiration_date:
        raise HTTPException(
            status_code=400,
            detail="Enter the expiration date, or tick \"No expiry printed\" if the vial has none.",
        )


def received_expiry_note(expiration_date: date | None, no_expiration_date: bool) -> str | None:
    """Audit note for a lot received with no printed expiry, or already past its date."""
    if expiration_date is None:
        return NO_EXPIRATION_NOTE if no_expiration_date else None
    if expiration_date < date.today():
        return f"Received already expired (expired {expiration_date.isoformat()})"
    return None


def receive_vials(
    db: Session,
    *,
    lot_id: UUID,
    quantity: int,
    storage_unit_id: UUID | None,
    user: User,
    commit: bool = True,
) -> list[Vial]:
    """Create ``quantity`` sealed vials for a lot and place them in storage.

    Vials fill the first empty cells of the chosen unit in row-major order,
    and the request fails if the unit doesn't have room. With no unit
    chosen, they go to the lab's temporary storage, which grows to fit, or
    stay unplaced if the lab has none.
    One ``vial.received`` audit entry is written on the lot for the whole
    batch, naming the cells used. Pass ``commit=False`` when the vials are
    part of a larger change (receiving against an order) that must save or
    fail as a whole.
    """
    lot = (
        db.query(Lot)
        .filter(Lot.id == lot_id, Lot.lab_id == user.lab_id)
        .first()
    )
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    # Find empty cells if storage unit specified, or auto-assign to temporary storage
    empty_cells: list[StorageCell] = []
    unit: StorageUnit | None = None

    if storage_unit_id:
        unit = (
            db.query(StorageUnit)
            .filter(StorageUnit.id == storage_unit_id, StorageUnit.lab_id == user.lab_id)
            .first()
        )
        if not unit:
            raise HTTPException(status_code=404, detail="Storage unit not found")
    else:
        # Auto-assign to temporary storage
        unit = get_temporary_storage(db, user.lab_id)
        if unit:
            storage_unit_id = unit.id

    if unit:
        # For temporary storage, ensure we have enough capacity
        if unit.is_temporary:
            # Count current vials + new quantity
            current_vial_count = (
                db.query(Vial)
                .join(StorageCell, Vial.location_cell_id == StorageCell.id)
                .filter(StorageCell.storage_unit_id == unit.id)
                .count()
            )
            ensure_temporary_storage_capacity(db, unit, current_vial_count + quantity)
            db.flush()

        # Get cells that don't have a vial assigned
        occupied_cell_ids = (
            db.query(Vial.location_cell_id)
            .filter(Vial.location_cell_id.isnot(None))
            .subquery()
        )
        empty_cells = (
            db.query(StorageCell)
            .filter(
                StorageCell.storage_unit_id == storage_unit_id,
                StorageCell.id.notin_(occupied_cell_ids),
            )
            .order_by(StorageCell.row, StorageCell.col)
            .limit(quantity)
            .all()
        )
        if len(empty_cells) < quantity and not unit.is_temporary:
            raise HTTPException(
                status_code=400,
                detail=f"Only {len(empty_cells)} empty cells available, need {quantity}",
            )

    vials = []
    for i in range(quantity):
        vial = Vial(
            lot_id=lot_id,
            lab_id=user.lab_id,
            status=VialStatus.SEALED,
            location_cell_id=empty_cells[i].id if i < len(empty_cells) else None,
        )
        db.add(vial)
        vials.append(vial)

    db.flush()

    # Build storage location description for the note
    storage_note = ""
    if empty_cells:
        unit = db.get(StorageUnit, empty_cells[0].storage_unit_id)
        unit_name = unit.name if unit else "Unknown"

        def _cell_label(c: StorageCell) -> str:
            return c.label or f"R{c.row + 1}C{c.col + 1}"

        def _cell_sort_key(c: StorageCell) -> tuple[int, int]:
            return (c.row, c.col)

        # Group consecutive cells into ranges
        sorted_cells = sorted(empty_cells, key=_cell_sort_key)
        runs: list[list[StorageCell]] = []
        for cell in sorted_cells:
            if runs and cell.row == runs[-1][-1].row and cell.col == runs[-1][-1].col + 1:
                runs[-1].append(cell)
            else:
                runs.append([cell])

        parts = []
        for run in runs:
            if len(run) == 1:
                parts.append(_cell_label(run[0]))
            else:
                parts.append(f"{_cell_label(run[0])}–{_cell_label(run[-1])}")

        storage_note = f" → {unit_name} [{', '.join(parts)}]"

    # Look up antibody for audit context
    ab = db.query(Antibody).filter(Antibody.id == lot.antibody_id).first()

    # Log a single batch event on the lot
    log_audit(
        db,
        lab_id=user.lab_id,
        user_id=user.id,
        action="vial.received",
        entity_type="lot",
        entity_id=lot_id,
        after_state={
            "lot_number": lot.lot_number,
            "antibody_target": ab.target if ab else None,
            "antibody_fluorochrome": ab.fluorochrome if ab else None,
            "quantity": quantity,
            "vial_ids": [str(v.id) for v in vials],
        },
        note=f"Received {quantity} vial{'s' if quantity != 1 else ''}{storage_note}",
    )

    if commit:
        db.commit()
    return vials


# Header on the 409s below naming which check stopped the open, so the client
# can react without parsing the message: "qc_failed" (never allowed),
# "qc_pending" (confirm and give a reason) or "expired" (confirm).
OPEN_CHECK_HEADER = "X-Open-Check"


def _lot_override_notes(lot: Lot, *, force: bool, qc_override_reason: str | None, today: date) -> list[str]:
    """Check that vials from ``lot`` may be opened and return the audit notes.

    A lot that failed QC is never usable, so it is refused with 409 even when
    ``force`` is set. A lot still pending QC, or one past its expiration
    date, is refused with 409 unless the user confirmed (``force``). Opening
    a pending lot also needs a typed reason (400 without one), since it
    bypasses QC. Each confirmed exception is returned as a note for the
    vial's audit entry.
    """
    if lot.qc_status == QCStatus.FAILED:
        raise HTTPException(
            status_code=409,
            detail=f"Lot {lot.lot_number} failed QC and can't be used.",
            headers={OPEN_CHECK_HEADER: "qc_failed"},
        )
    expired = lot.expiration_date is not None and lot.expiration_date < today
    if not force:
        if lot.qc_status != QCStatus.APPROVED:
            raise HTTPException(
                status_code=409,
                detail=f"Lot {lot.lot_number} QC status is '{lot.qc_status.value}'. Lot must be approved before opening vials.",
                headers={OPEN_CHECK_HEADER: "qc_pending"},
            )
        if expired:
            raise HTTPException(
                status_code=409,
                detail=f"Lot {lot.lot_number} expired on {lot.expiration_date.isoformat()}.",
                headers={OPEN_CHECK_HEADER: "expired"},
            )
    notes: list[str] = []
    if lot.qc_status != QCStatus.APPROVED:
        reason = (qc_override_reason or "").strip()
        if not reason:
            raise HTTPException(
                status_code=400,
                detail=f"Give a reason for opening lot {lot.lot_number} before it has passed QC.",
            )
        notes.append(f"QC override: lot status was '{lot.qc_status.value}'; reason: {reason}")
    if expired:
        notes.append(f"Expired lot override: lot expired {lot.expiration_date.isoformat()}")
    return notes


def open_vial(
    db: Session,
    *,
    vial_id: UUID,
    cell_id: UUID,
    user: User,
    force: bool = False,
    qc_override_reason: str | None = None,
    skip_older_lot_note: str | None = None,
) -> Vial:
    """Open a sealed vial and take it out of storage.

    ``cell_id`` must be the cell the vial is in. The user selects it on the
    grid, which guards against pulling the wrong tube. A lot that failed QC
    is always refused. A lot pending QC or past its expiration date is
    refused with 409 unless ``force`` is set (a pending lot also needs
    ``qc_override_reason``), and the override is recorded
    in the audit note, along with ``skip_older_lot_note`` when the user
    chose this lot over an older one. The open vial's expiry is the
    earlier of the antibody's open stability and the lot's expiration date,
    using whichever of the two is set.
    """
    vial = (
        db.query(Vial)
        .filter(Vial.id == vial_id, Vial.lab_id == user.lab_id)
        .first()
    )
    if not vial:
        raise HTTPException(status_code=404, detail="Vial not found")

    if vial.status != VialStatus.SEALED:
        raise HTTPException(status_code=400, detail=f"Vial is '{vial.status.value}', expected 'sealed'")

    # Confirm the user clicked the correct cell
    if vial.location_cell_id != cell_id:
        raise HTTPException(
            status_code=400,
            detail="Selected cell does not match vial location. Please select the correct cell.",
        )

    lot = db.query(Lot).filter(Lot.id == vial.lot_id).first()
    override_notes = _lot_override_notes(
        lot, force=force, qc_override_reason=qc_override_reason, today=date.today()
    )

    before = snapshot_vial(vial, db=db)

    # Check sealed_counts_only lab setting
    lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
    sealed_only = lab and (lab.settings or {}).get("sealed_counts_only", False)

    now = datetime.now(timezone.utc)

    if sealed_only:
        # Direct SEALED → DEPLETED
        vial.status = VialStatus.DEPLETED
        vial.opened_at = now
        vial.opened_by = user.id
        vial.depleted_at = now
        vial.depleted_by = user.id
        vial.location_cell_id = None
        # Log the user's open action
        open_note_parts = list(override_notes)
        if skip_older_lot_note:
            open_note_parts.append(f"Skipped older lot: {skip_older_lot_note}")
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.opened",
            entity_type="vial",
            entity_id=vial.id,
            before_state=before,
            after_state=snapshot_vial(vial, db=db),
            note="; ".join(open_note_parts) if open_note_parts else None,
        )
        # Log the automatic depletion as a system action
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.depleted",
            entity_type="vial",
            entity_id=vial.id,
            after_state=snapshot_vial(vial, db=db),
            note="Auto-depleted (sealed counts only)",
        )
    else:
        vial.status = VialStatus.OPENED
        vial.opened_at = now
        vial.opened_by = user.id
        vial.location_cell_id = None  # free the cell

        # Calculate open expiration: min(stability expiration, lot expiration)
        if lot:
            antibody = db.query(Antibody).filter(Antibody.id == lot.antibody_id).first()
            stability_exp = None
            if antibody and antibody.stability_days:
                stability_exp = (vial.opened_at + timedelta(days=antibody.stability_days)).date()
            lot_exp = lot.expiration_date
            if stability_exp and lot_exp:
                vial.open_expiration = min(stability_exp, lot_exp)
            elif stability_exp:
                vial.open_expiration = stability_exp
            elif lot_exp:
                vial.open_expiration = lot_exp

        note_parts = list(override_notes)
        if skip_older_lot_note:
            note_parts.append(f"Skipped older lot: {skip_older_lot_note}")
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.opened",
            entity_type="vial",
            entity_id=vial.id,
            before_state=before,
            after_state=snapshot_vial(vial, db=db),
            note="; ".join(note_parts) if note_parts else None,
        )

    db.commit()
    return vial


def deplete_vial(
    db: Session,
    *,
    vial_id: UUID,
    user: User,
) -> Vial:
    """Mark an opened vial as used up."""
    vial = (
        db.query(Vial)
        .filter(Vial.id == vial_id, Vial.lab_id == user.lab_id)
        .first()
    )
    if not vial:
        raise HTTPException(status_code=404, detail="Vial not found")

    if vial.status != VialStatus.OPENED:
        raise HTTPException(status_code=400, detail=f"Vial is '{vial.status.value}', expected 'opened'")

    before = snapshot_vial(vial, db=db)

    vial.status = VialStatus.DEPLETED
    vial.depleted_at = datetime.now(timezone.utc)
    vial.depleted_by = user.id
    vial.location_cell_id = None  # free the cell

    log_audit(
        db,
        lab_id=user.lab_id,
        user_id=user.id,
        action="vial.depleted",
        entity_type="vial",
        entity_id=vial.id,
        before_state=before,
        after_state=snapshot_vial(vial, db=db),
    )

    db.commit()
    return vial


def deplete_all_opened(
    db: Session,
    *,
    lot_id: UUID,
    user: User,
) -> list[Vial]:
    """Deplete all opened vials for a lot in one operation."""
    lot = (
        db.query(Lot)
        .filter(Lot.id == lot_id, Lot.lab_id == user.lab_id)
        .first()
    )
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    vials = (
        db.query(Vial)
        .filter(
            Vial.lot_id == lot_id,
            Vial.lab_id == user.lab_id,
            Vial.status == VialStatus.OPENED,
        )
        .all()
    )
    if not vials:
        raise HTTPException(status_code=400, detail="No opened vials to deplete")

    now = datetime.now(timezone.utc)
    for vial in vials:
        before = snapshot_vial(vial, db=db)
        vial.status = VialStatus.DEPLETED
        vial.depleted_at = now
        vial.depleted_by = user.id
        vial.location_cell_id = None
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.depleted",
            entity_type="vial",
            entity_id=vial.id,
            before_state=before,
            after_state=snapshot_vial(vial, db=db),
            note="Bulk deplete all",
        )

    db.commit()
    return vials


def deplete_all_lot(
    db: Session,
    *,
    lot_id: UUID,
    user: User,
) -> list[Vial]:
    """Deplete ALL non-depleted vials (sealed + opened) for a lot."""
    lot = (
        db.query(Lot)
        .filter(Lot.id == lot_id, Lot.lab_id == user.lab_id)
        .first()
    )
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")

    vials = (
        db.query(Vial)
        .filter(
            Vial.lot_id == lot_id,
            Vial.lab_id == user.lab_id,
            Vial.status.in_([VialStatus.SEALED, VialStatus.OPENED]),
        )
        .all()
    )
    if not vials:
        raise HTTPException(status_code=400, detail="No active vials to deplete")

    now = datetime.now(timezone.utc)
    for vial in vials:
        before = snapshot_vial(vial, db=db)
        was_sealed = vial.status == VialStatus.SEALED
        vial.status = VialStatus.DEPLETED
        vial.depleted_at = now
        vial.depleted_by = user.id
        if was_sealed:
            vial.opened_at = now
            vial.opened_by = user.id
        vial.location_cell_id = None
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.depleted",
            entity_type="vial",
            entity_id=vial.id,
            before_state=before,
            after_state=snapshot_vial(vial, db=db),
            note="Bulk deplete entire lot",
        )

    db.commit()
    return vials


def open_vials_bulk(
    db: Session,
    *,
    cell_ids: list[UUID],
    user: User,
    force: bool = False,
    qc_override_reason: str | None = None,
    skip_older_lot_note: str | None = None,
) -> list[Vial]:
    """Open multiple sealed vials by their cell IDs in a single transaction."""
    if not cell_ids:
        raise HTTPException(status_code=400, detail="No cells specified")

    # Resolve cells to vials
    cells = (
        db.query(StorageCell)
        .filter(StorageCell.id.in_(cell_ids))
        .all()
    )
    if len(cells) != len(cell_ids):
        raise HTTPException(status_code=400, detail="One or more cells not found")

    # Find vials in those cells
    vials = (
        db.query(Vial)
        .filter(
            Vial.location_cell_id.in_(cell_ids),
            Vial.lab_id == user.lab_id,
        )
        .all()
    )
    if len(vials) != len(cell_ids):
        raise HTTPException(status_code=400, detail="One or more cells do not contain a vial")

    # Validate all are sealed
    for vial in vials:
        if vial.status != VialStatus.SEALED:
            raise HTTPException(
                status_code=400,
                detail=f"Vial in cell is '{vial.status.value}', expected 'sealed'",
            )

    lot_ids = {v.lot_id for v in vials}
    lots = {lot.id: lot for lot in db.query(Lot).filter(Lot.id.in_(lot_ids)).all()}
    today = date.today()
    override_notes = {
        lot.id: _lot_override_notes(lot, force=force, qc_override_reason=qc_override_reason, today=today)
        for lot in lots.values()
    }

    # Check lab setting
    lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
    sealed_only = lab and (lab.settings or {}).get("sealed_counts_only", False)

    now = datetime.now(timezone.utc)

    # Pre-load antibodies for expiration calc
    ab_ids = {lot.antibody_id for lot in lots.values()}
    antibodies = {ab.id: ab for ab in db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()}

    for vial in vials:
        lot = lots[vial.lot_id]
        before = snapshot_vial(vial, db=db)

        if sealed_only:
            vial.status = VialStatus.DEPLETED
            vial.opened_at = now
            vial.opened_by = user.id
            vial.depleted_at = now
            vial.depleted_by = user.id
            vial.location_cell_id = None
            open_note_parts = ["Bulk open", *override_notes[lot.id]]
            if skip_older_lot_note:
                open_note_parts.append(f"Skipped older lot: {skip_older_lot_note}")
            log_audit(
                db,
                lab_id=user.lab_id,
                user_id=user.id,
                action="vial.opened",
                entity_type="vial",
                entity_id=vial.id,
                before_state=before,
                after_state=snapshot_vial(vial, db=db),
                note="; ".join(open_note_parts),
            )
            log_audit(
                db,
                lab_id=user.lab_id,
                user_id=user.id,
                action="vial.depleted",
                entity_type="vial",
                entity_id=vial.id,
                after_state=snapshot_vial(vial, db=db),
                note="Auto-depleted (sealed counts only)",
            )
        else:
            vial.status = VialStatus.OPENED
            vial.opened_at = now
            vial.opened_by = user.id
            vial.location_cell_id = None

            antibody = antibodies.get(lot.antibody_id)
            stability_exp = None
            if antibody and antibody.stability_days:
                stability_exp = (now + timedelta(days=antibody.stability_days)).date()
            lot_exp = lot.expiration_date
            if stability_exp and lot_exp:
                vial.open_expiration = min(stability_exp, lot_exp)
            elif stability_exp:
                vial.open_expiration = stability_exp
            elif lot_exp:
                vial.open_expiration = lot_exp

            note_parts = ["Bulk open", *override_notes[lot.id]]
            if skip_older_lot_note:
                note_parts.append(f"Skipped older lot: {skip_older_lot_note}")
            log_audit(
                db,
                lab_id=user.lab_id,
                user_id=user.id,
                action="vial.opened",
                entity_type="vial",
                entity_id=vial.id,
                before_state=before,
                after_state=snapshot_vial(vial, db=db),
                note="; ".join(note_parts),
            )

    db.commit()
    return vials


def deplete_vials_bulk(
    db: Session,
    *,
    vial_ids: list[UUID],
    user: User,
) -> list[Vial]:
    """Deplete specific vials by their IDs in a single transaction."""
    if not vial_ids:
        raise HTTPException(status_code=400, detail="No vials specified")

    vials = (
        db.query(Vial)
        .filter(Vial.id.in_(vial_ids), Vial.lab_id == user.lab_id)
        .all()
    )
    if len(vials) != len(vial_ids):
        raise HTTPException(status_code=404, detail="One or more vials not found")

    for vial in vials:
        if vial.status != VialStatus.OPENED:
            raise HTTPException(
                status_code=400,
                detail=f"Vial is '{vial.status.value}', expected 'opened'",
            )

    now = datetime.now(timezone.utc)
    for vial in vials:
        before = snapshot_vial(vial, db=db)
        vial.status = VialStatus.DEPLETED
        vial.depleted_at = now
        vial.depleted_by = user.id
        vial.location_cell_id = None
        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vial.depleted",
            entity_type="vial",
            entity_id=vial.id,
            before_state=before,
            after_state=snapshot_vial(vial, db=db),
            note="Bulk deplete selected",
        )

    db.commit()
    return vials


def return_to_storage(
    db: Session,
    *,
    vial_id: UUID,
    cell_id: UUID,
    user: User,
) -> Vial:
    """Place an opened vial back into a storage cell."""
    vial = (
        db.query(Vial)
        .filter(Vial.id == vial_id, Vial.lab_id == user.lab_id)
        .first()
    )
    if not vial:
        raise HTTPException(status_code=404, detail="Vial not found")

    if vial.status != VialStatus.OPENED:
        raise HTTPException(status_code=400, detail=f"Vial is '{vial.status.value}', expected 'opened'")

    # Verify cell exists and is empty
    cell = db.query(StorageCell).filter(StorageCell.id == cell_id).first()
    if not cell:
        raise HTTPException(status_code=404, detail="Storage cell not found")

    # Verify cell's storage unit belongs to user's lab
    unit = (
        db.query(StorageUnit)
        .filter(StorageUnit.id == cell.storage_unit_id, StorageUnit.lab_id == user.lab_id)
        .first()
    )
    if not unit:
        raise HTTPException(status_code=403, detail="Storage unit does not belong to your lab")

    # Check cell is empty
    occupant = (
        db.query(Vial)
        .filter(Vial.location_cell_id == cell_id, Vial.id != vial_id)
        .first()
    )
    if occupant:
        raise HTTPException(status_code=400, detail="Cell is already occupied")

    before = snapshot_vial(vial, db=db)

    vial.location_cell_id = cell_id

    log_audit(
        db,
        lab_id=user.lab_id,
        user_id=user.id,
        action="vial.returned_to_storage",
        entity_type="vial",
        entity_id=vial.id,
        before_state=before,
        after_state=snapshot_vial(vial, db=db),
    )

    db.commit()
    return vial


def correct_vial(
    db: Session,
    *,
    vial_id: UUID,
    note: str,
    user: User,
    revert_to: VialStatus,
    restore_cell_id: UUID | None = None,
) -> Vial:
    """Undo one status change made by mistake: an open or a depletion.

    Reverting to SEALED undoes an open and may put the vial back in a cell
    of the user's lab. Reverting to OPENED undoes a depletion. Any other
    starting status is refused with 400 and nothing is written.
    """
    vial = (
        db.query(Vial)
        .filter(Vial.id == vial_id, Vial.lab_id == user.lab_id)
        .first()
    )
    if not vial:
        raise HTTPException(status_code=404, detail="Vial not found")

    # Each correction undoes exactly one step. Labs with sealed_counts_only
    # deplete a vial as soon as it is opened, so undoing that open starts
    # from DEPLETED.
    if revert_to == VialStatus.SEALED:
        allowed_from = {VialStatus.OPENED}
        lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
        if lab and (lab.settings or {}).get("sealed_counts_only", False):
            allowed_from.add(VialStatus.DEPLETED)
    else:
        allowed_from = {VialStatus.DEPLETED}
    if vial.status not in allowed_from:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot revert a '{vial.status.value}' vial to '{revert_to.value}'",
        )

    before = snapshot_vial(vial, db=db)

    if revert_to == VialStatus.SEALED:
        vial.opened_at = None
        vial.opened_by = None
        vial.depleted_at = None
        vial.depleted_by = None
        if restore_cell_id:
            cell = (
                db.query(StorageCell)
                .join(StorageUnit, StorageCell.storage_unit_id == StorageUnit.id)
                .filter(StorageCell.id == restore_cell_id, StorageUnit.lab_id == user.lab_id)
                .first()
            )
            if not cell:
                raise HTTPException(status_code=404, detail="Storage cell not found")
            # Verify cell is empty
            existing = (
                db.query(Vial)
                .filter(Vial.location_cell_id == restore_cell_id, Vial.id != vial_id)
                .first()
            )
            if existing:
                raise HTTPException(status_code=400, detail="Cell is occupied by another vial")
            vial.location_cell_id = restore_cell_id
    else:
        vial.depleted_at = None
        vial.depleted_by = None
    vial.status = revert_to

    log_audit(
        db,
        lab_id=user.lab_id,
        user_id=user.id,
        action="vial.corrected",
        entity_type="vial",
        entity_id=vial.id,
        before_state=before,
        after_state=snapshot_vial(vial, db=db),
        note=note,
    )

    db.commit()
    return vial


def move_vials(
    db: Session,
    *,
    vial_ids: list[UUID],
    target_unit_id: UUID,
    start_cell_id: UUID | None,
    target_cell_ids: list[UUID] | None = None,
    user: User,
) -> list[Vial]:
    """
    Move vials to a different storage unit.
    If target_cell_ids is provided, vials are placed into exactly those cells.
    Elif start_cell_id is provided, vials are placed starting from that cell.
    Otherwise, they're placed in the next available cells in row-major order.
    """
    if not vial_ids:
        raise HTTPException(status_code=400, detail="No vials specified")

    # Verify target unit belongs to user's lab
    target_unit = (
        db.query(StorageUnit)
        .filter(StorageUnit.id == target_unit_id, StorageUnit.lab_id == user.lab_id)
        .first()
    )
    if not target_unit:
        raise HTTPException(status_code=404, detail="Target storage unit not found")

    # Get all vials and verify they belong to user's lab
    vials = (
        db.query(Vial)
        .filter(Vial.id.in_(vial_ids), Vial.lab_id == user.lab_id)
        .all()
    )
    if len(vials) != len(vial_ids):
        raise HTTPException(status_code=404, detail="One or more vials not found")

    # Batch-load lots for validation and audit
    lot_ids = list({v.lot_id for v in vials})
    lots_map: dict[UUID, Lot] = {
        lot.id: lot
        for lot in db.query(Lot).filter(Lot.id.in_(lot_ids)).all()
    }

    # Verify all vials are not depleted and not from archived lots
    for vial in vials:
        if vial.status == VialStatus.DEPLETED:
            raise HTTPException(status_code=400, detail="Cannot move depleted vials")
        lot = lots_map.get(vial.lot_id)
        if lot and lot.is_archived:
            raise HTTPException(status_code=400, detail="Cannot move vials from archived lots")

    # For temporary storage, ensure capacity
    if target_unit.is_temporary:
        current_vial_count = (
            db.query(Vial)
            .join(StorageCell, Vial.location_cell_id == StorageCell.id)
            .filter(StorageCell.storage_unit_id == target_unit_id)
            .count()
        )
        # Count vials not already in this unit (batch query instead of per-vial)
        source_cell_ids = [v.location_cell_id for v in vials if v.location_cell_id is not None]
        already_in_target = set()
        if source_cell_ids:
            already_in_target = {
                c.id for c in db.query(StorageCell)
                .filter(StorageCell.id.in_(source_cell_ids), StorageCell.storage_unit_id == target_unit_id)
                .all()
            }
        vials_to_add = sum(1 for v in vials if v.location_cell_id is None or v.location_cell_id not in already_in_target)
        ensure_temporary_storage_capacity(db, target_unit, current_vial_count + vials_to_add)
        db.flush()

    # Get available cells in target unit (exclude archived-lot vials to match grid display)
    occupied_cell_ids = (
        db.query(Vial.location_cell_id)
        .join(Lot, Vial.lot_id == Lot.id)
        .filter(
            Vial.location_cell_id.isnot(None),
            ~Vial.id.in_(vial_ids),  # Exclude vials being moved
            Lot.is_archived.is_(False),
        )
        .subquery()
    )

    # If target_cell_ids specified, place vials into exactly those cells
    if target_cell_ids:
        if len(target_cell_ids) != len(vials):
            raise HTTPException(
                status_code=400,
                detail=f"Number of target cells ({len(target_cell_ids)}) must match number of vials ({len(vials)})",
            )
        target_cells = (
            db.query(StorageCell)
            .filter(
                StorageCell.id.in_(target_cell_ids),
                StorageCell.storage_unit_id == target_unit_id,
                StorageCell.id.notin_(occupied_cell_ids),
            )
            .all()
        )
        if len(target_cells) != len(target_cell_ids):
            raise HTTPException(
                status_code=400,
                detail="One or more target cells are invalid or occupied",
            )
        # Preserve the order from target_cell_ids
        cell_by_id = {c.id: c for c in target_cells}
        empty_cells = [cell_by_id[cid] for cid in target_cell_ids]
    else:
        cells_query = (
            db.query(StorageCell)
            .filter(
                StorageCell.storage_unit_id == target_unit_id,
                StorageCell.id.notin_(occupied_cell_ids),
            )
            .order_by(StorageCell.row, StorageCell.col)
        )

        # If start_cell_id specified, filter to cells at or after that position
        if start_cell_id:
            start_cell = db.query(StorageCell).filter(StorageCell.id == start_cell_id).first()
            if not start_cell or start_cell.storage_unit_id != target_unit_id:
                raise HTTPException(status_code=400, detail="Invalid start cell")
            cells_query = cells_query.filter(
                (StorageCell.row > start_cell.row) |
                ((StorageCell.row == start_cell.row) & (StorageCell.col >= start_cell.col))
            )

        empty_cells = cells_query.limit(len(vials)).all()

    if len(empty_cells) < len(vials):
        raise HTTPException(
            status_code=400,
            detail=f"Not enough empty cells in target unit. Need {len(vials)}, have {len(empty_cells)}",
        )

    # Batch-load source cells and units for label resolution
    source_cell_id_list = [v.location_cell_id for v in vials if v.location_cell_id]
    source_cells_map: dict[UUID, StorageCell] = {}
    source_units_map: dict[UUID, StorageUnit] = {}
    if source_cell_id_list:
        source_cells = db.query(StorageCell).filter(StorageCell.id.in_(source_cell_id_list)).all()
        source_cells_map = {c.id: c for c in source_cells}
        source_unit_ids = list({c.storage_unit_id for c in source_cells})
        if source_unit_ids:
            source_units = db.query(StorageUnit).filter(StorageUnit.id.in_(source_unit_ids)).all()
            source_units_map = {u.id: u for u in source_units}

    # Snapshot before state and track source locations per vial
    before_snapshots: list[dict] = []
    source_labels: list[str] = []
    for vial in vials:
        before_snapshots.append(snapshot_vial(vial, db=db))
        if vial.location_cell_id:
            old_cell = source_cells_map.get(vial.location_cell_id)
            if old_cell:
                old_unit = source_units_map.get(old_cell.storage_unit_id)
                source_labels.append(f"{old_unit.name if old_unit else 'Unknown'} [{old_cell.label}]")
            else:
                source_labels.append("unassigned")
        else:
            source_labels.append("unassigned")

    # Move vials to new cells
    for i, vial in enumerate(vials):
        vial.location_cell_id = empty_cells[i].id

    # Consolidated audit: one entry per lot
    lots_vials: dict[UUID, list[int]] = defaultdict(list)
    for i, vial in enumerate(vials):
        lots_vials[vial.lot_id].append(i)

    for lot_id, indices in lots_vials.items():
        lot = lots_map.get(lot_id)
        lot_label = lot.lot_number if lot else str(lot_id)[:8]

        # Group source cells by container (same bracketed format as target)
        source_by_unit: dict[str, list[str]] = {}
        for i in indices:
            lbl = source_labels[i]
            if lbl == "unassigned":
                source_by_unit.setdefault("unassigned", [])
            else:
                # source_labels[i] is "UnitName [CellLabel]" — split on last " ["
                bracket = lbl.rfind(" [")
                if bracket > 0:
                    uname = lbl[:bracket]
                    cell = lbl[bracket + 2 : -1]  # strip trailing ]
                    source_by_unit.setdefault(uname, []).append(cell)
                else:
                    source_by_unit.setdefault(lbl, [])
        source_parts = []
        for unit_name, cells in source_by_unit.items():
            if unit_name == "unassigned" or not cells:
                source_parts.append(unit_name)
            else:
                source_parts.append(f"{unit_name} [{', '.join(dict.fromkeys(cells))}]")
        source_desc = ", ".join(source_parts)
        target_cells = [empty_cells[i].label for i in indices]
        target_desc = f"{target_unit.name} [{', '.join(target_cells)}]"

        log_audit(
            db,
            lab_id=user.lab_id,
            user_id=user.id,
            action="vials.moved",
            entity_type="lot",
            entity_id=lot_id,
            before_state={
                "lot_number": lot_label,
                "vial_count": len(indices),
                "vials": [before_snapshots[i] for i in indices],
            },
            after_state={
                "lot_number": lot_label,
                "vial_count": len(indices),
                "vials": [snapshot_vial(vials[i], db=db) for i in indices],
            },
            note=f"Moved {len(indices)} vial(s) of lot {lot_label} from {source_desc} to {target_desc}",
        )

    db.commit()
    return vials
