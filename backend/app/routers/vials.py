"""Vial endpoints: receive, open, deplete, return to storage, correct and move.

Apart from the list query, each endpoint calls ``services/vial_service.py``,
where the rules live.
"""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import User, UserRole, Vial, VialStatus
from app.schemas.schemas import (
    BulkDepleteRequest,
    BulkOpenRequest,
    ReturnToStorageRequest,
    VialCorrectionRequest,
    VialIntakeRequest,
    VialMoveRequest,
    VialMoveResult,
    VialOpenRequest,
    VialOut,
)
from app.services import order_service
from app.services.order_email import send_order_emails
from app.services.vial_service import (
    correct_vial,
    deplete_vial,
    deplete_vials_bulk,
    move_vials,
    open_vial,
    open_vials_bulk,
    receive_vials,
    return_to_storage,
)

router = APIRouter(prefix="/api/vials", tags=["vials"])


def _flag_low_stock(db: Session, user: User, vials: list[Vial], background_tasks: BackgroundTasks) -> None:
    """After vials leave sealed stock, request orders for antibodies now below their reorder point."""
    antibody_ids = order_service.antibody_ids_for_lots(db, user.lab_id, {v.lot_id for v in vials})
    background_tasks.add_task(send_order_emails, order_service.flag_low_stock(db, user, antibody_ids))


@router.get("/", response_model=list[VialOut])
def list_vials(
    lot_id: UUID | None = None,
    status: VialStatus | None = None,
    storage_unit_id: UUID | None = None,
    lab_id: UUID | None = None,
    limit: int = 500,
    offset: int = 0,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The lab's vials, optionally for one lot, status or storage unit, paged (500 at a time by default)."""
    q = db.query(Vial)
    if current_user.role == UserRole.SUPER_ADMIN and lab_id:
        q = q.filter(Vial.lab_id == lab_id)
    else:
        q = q.filter(Vial.lab_id == current_user.lab_id)

    if lot_id:
        q = q.filter(Vial.lot_id == lot_id)
    if status:
        q = q.filter(Vial.status == status)
    if storage_unit_id:
        from app.models.models import StorageCell

        cell_ids = (
            db.query(StorageCell.id)
            .filter(StorageCell.storage_unit_id == storage_unit_id)
            .subquery()
        )
        q = q.filter(Vial.location_cell_id.in_(cell_ids))
    return q.order_by(Vial.received_at.desc()).offset(offset).limit(min(limit, 1000)).all()


@router.post("/receive", response_model=list[VialOut])
def intake_vials(
    body: VialIntakeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Receive 1 to 100 sealed vials into a lot, placed in the chosen storage unit (or temporary storage)."""
    if body.quantity < 1 or body.quantity > 100:
        raise HTTPException(status_code=400, detail="Quantity must be between 1 and 100")
    return receive_vials(
        db,
        lot_id=body.lot_id,
        quantity=body.quantity,
        storage_unit_id=body.storage_unit_id,
        user=current_user,
    )


@router.post("/{vial_id}/open", response_model=VialOut)
def open_vial_endpoint(
    vial_id: UUID,
    body: VialOpenRequest,
    background_tasks: BackgroundTasks,
    force: bool = False,
    skip_older_lot_note: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Open a sealed vial from the cell the tech picked on the grid, then request a reorder
    if sealed stock fell below the reorder point.

    ``force`` with a reason opens a vial from a lot pending QC or past expiry;
    ``skip_older_lot_note`` records why a newer lot was used before an older one. Both go
    into the audit note.
    """
    vial = open_vial(
        db,
        vial_id=vial_id,
        cell_id=body.cell_id,
        user=current_user,
        force=force,
        qc_override_reason=body.qc_override_reason,
        skip_older_lot_note=skip_older_lot_note,
    )
    _flag_low_stock(db, current_user, [vial], background_tasks)
    return vial


@router.post("/{vial_id}/deplete", response_model=VialOut)
def deplete_vial_endpoint(
    vial_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Mark an opened vial as used up."""
    return deplete_vial(db, vial_id=vial_id, user=current_user)


@router.post("/bulk-open", response_model=list[VialOut])
def bulk_open_vials(
    body: BulkOpenRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Open the vials in several selected cells at once, with the same QC and expiry rules
    as opening one, then request reorders where stock fell low.
    """
    vials = open_vials_bulk(
        db,
        cell_ids=body.cell_ids,
        user=current_user,
        force=body.force,
        qc_override_reason=body.qc_override_reason,
        skip_older_lot_note=body.skip_older_lot_note,
    )
    _flag_low_stock(db, current_user, vials, background_tasks)
    return vials


@router.post("/bulk-deplete", response_model=list[VialOut])
def bulk_deplete_vials(
    body: BulkDepleteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Mark several opened vials as used up at once."""
    return deplete_vials_bulk(db, vial_ids=body.vial_ids, user=current_user)


@router.post("/{vial_id}/return-to-storage", response_model=VialOut)
def return_to_storage_endpoint(
    vial_id: UUID,
    body: ReturnToStorageRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Put an opened vial back in a storage cell, for labs that keep open vials in the fridge between runs."""
    return return_to_storage(db, vial_id=vial_id, cell_id=body.cell_id, user=current_user)


@router.post("/{vial_id}/correct/revert-open", response_model=VialOut)
def revert_open(
    vial_id: UUID,
    body: VialCorrectionRequest,
    restore_cell_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)),
):
    """Undo an open made by mistake: the vial goes back to sealed.

    ``restore_cell_id`` puts it back in a storage cell. The note is required
    and goes in the audit entry.
    """
    return correct_vial(
        db,
        vial_id=vial_id,
        note=body.note,
        user=current_user,
        revert_to=VialStatus.SEALED,
        restore_cell_id=restore_cell_id,
    )


@router.post("/{vial_id}/correct/revert-deplete", response_model=VialOut)
def revert_deplete(
    vial_id: UUID,
    body: VialCorrectionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)),
):
    """Undo a depletion made by mistake: the vial goes back to opened."""
    return correct_vial(
        db,
        vial_id=vial_id,
        note=body.note,
        user=current_user,
        revert_to=VialStatus.OPENED,
    )


@router.post("/move", response_model=VialMoveResult)
def move_vials_endpoint(
    body: VialMoveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)),
):
    """Move one or more vials to a different storage unit."""
    vials = move_vials(
        db,
        vial_ids=body.vial_ids,
        target_unit_id=body.target_unit_id,
        start_cell_id=body.start_cell_id,
        target_cell_ids=body.target_cell_ids,
        user=current_user,
    )
    return VialMoveResult(moved_count=len(vials), vials=vials)
