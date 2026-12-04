"""HTTP endpoints for general lab supplies (gloves, tips, buffers).

Every role can view supplies. Techs and up change stock (receive, use, count,
discard); supervisors and up manage the catalog. All of it is refused when the
lab has switched supplies off in Settings.
"""
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import Lab, User, UserRole
from app.schemas.schemas import (
    SupplyCount,
    SupplyCreate,
    SupplyDiscard,
    SupplyImportResult,
    SupplyMovementOut,
    SupplyOut,
    SupplyReceive,
    SupplyUpdate,
    SupplyUse,
)
from app.services import order_service, supply_import, supply_service
from app.services.order_email import send_order_emails
from app.services.pdf_renderer import render_supply_count_sheet_pdf

router = APIRouter(prefix="/api/supplies", tags=["supplies"])

_STOCK_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)
_CATALOG_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def _lab(db: Session, user: User) -> Lab:
    """The caller's lab, refusing super admins outside a lab and labs with supplies off."""
    if not user.lab_id:
        raise HTTPException(status_code=400, detail="Select a lab to manage its supplies")
    lab = db.get(Lab, user.lab_id)
    if not supply_service.supplies_enabled(lab):
        raise HTTPException(status_code=403, detail="Supplies are turned off for this lab")
    return lab


def _respond(db: Session, supply) -> SupplyOut:
    """Commit the change and return the supply with fresh stock totals."""
    db.commit()
    db.refresh(supply)
    return supply_service.to_out(db, [supply])[0]


def _flag_low(db: Session, user: User, supplies, background_tasks: BackgroundTasks) -> None:
    """After use, a discard or a count has been saved, request an order for anything now low.

    Creating or editing a supply doesn't flag it, so a lab entering its items
    before counting them doesn't get a request for every one.
    """
    emails = order_service.flag_low_supplies(db, user, [s.id for s in supplies])
    background_tasks.add_task(send_order_emails, emails)


@router.get("/", response_model=list[SupplyOut])
def list_supplies(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The lab's supplies with stock on hand, low and over flags, lots on the shelf and any
    open order; archived ones on request.
    """
    lab = _lab(db, current_user)
    return supply_service.to_out(db, supply_service.list_supplies(db, lab.id, include_inactive))


@router.get("/count-sheet.pdf")
def count_sheet(
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Download a printable count sheet (PDF) listing every supply and location, for walking
    the shelves during a stock count.
    """
    lab = _lab(db, current_user)
    pdf = render_supply_count_sheet_pdf(
        supply_service.count_sheet_rows(db, lab.id), lab.name,
        pulled_by=current_user.full_name, tz=tz,
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="SupplyCountSheet.pdf"'},
    )


@router.get("/export.csv")
def export_supplies(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """The supply list as a spreadsheet to edit and upload to /import."""
    lab = _lab(db, current_user)
    return Response(
        content=supply_import.export_csv(db, lab.id),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="Supplies.csv"'},
    )


@router.post("/import", response_model=SupplyImportResult)
def import_supplies(
    file: UploadFile = File(...),
    apply: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """Preview a supply spreadsheet, or save it with ``apply=true`` once the preview is clean."""
    lab = _lab(db, current_user)
    raw = file.file.read(supply_import.MAX_BYTES + 1)
    result = supply_import.import_supplies(db, current_user, lab.id, raw, apply)
    if apply:
        db.commit()
    return result


@router.post("/count", response_model=list[SupplyOut])
def record_count(
    body: SupplyCount,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_STOCK_ROLES)),
):
    """Save a stock count for several supplies at once, setting each to what was found on
    the shelf. Requests restock orders afterwards for any that are now low.
    """
    lab = _lab(db, current_user)
    supplies = supply_service.record_counts(db, current_user, lab.id, body.entries, body.note)
    db.commit()
    _flag_low(db, current_user, supplies, background_tasks)
    for s in supplies:
        db.refresh(s)
    return supply_service.to_out(db, supplies)


@router.post("/", response_model=SupplyOut)
def create_supply(
    body: SupplyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """Add a supply to the lab's catalog. Supervisors and up."""
    _lab(db, current_user)
    return _respond(db, supply_service.create_supply(db, current_user, body))


@router.get("/{supply_id}", response_model=SupplyOut)
def get_supply(
    supply_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One supply with its stock details."""
    lab = _lab(db, current_user)
    return supply_service.to_out(db, [supply_service.get_supply(db, lab.id, supply_id)])[0]


@router.get("/{supply_id}/movements", response_model=list[SupplyMovementOut])
def list_movements(
    supply_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A supply's recent stock changes (received, used, counted, discarded), newest first,
    for its history panel.
    """
    lab = _lab(db, current_user)
    return supply_service.list_movements(db, supply_service.get_supply(db, lab.id, supply_id), limit)


@router.patch("/{supply_id}", response_model=SupplyOut)
def update_supply(
    supply_id: UUID,
    body: SupplyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """Edit a supply's details. The row is locked first so a stock change at the same moment can't be lost."""
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id, for_update=True)
    return _respond(db, supply_service.update_supply(db, current_user, supply, body))


@router.post("/{supply_id}/archive", response_model=SupplyOut)
def archive_supply(
    supply_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """Archive a supply so it leaves the list but keeps its history."""
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id)
    return _respond(db, supply_service.set_active(db, current_user, supply, False))


@router.post("/{supply_id}/restore", response_model=SupplyOut)
def restore_supply(
    supply_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_CATALOG_ROLES)),
):
    """Bring an archived supply back."""
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id)
    return _respond(db, supply_service.set_active(db, current_user, supply, True))


@router.post("/{supply_id}/receive", response_model=SupplyOut)
def receive_supply(
    supply_id: UUID,
    body: SupplyReceive,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_STOCK_ROLES)),
):
    """Add stock, in boxes or in cases converted to boxes, into a lot when the supply tracks expiry."""
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id, for_update=True)
    return _respond(db, supply_service.receive(db, current_user, supply, body))


@router.post("/{supply_id}/use", response_model=SupplyOut)
def use_supply(
    supply_id: UUID,
    body: SupplyUse,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_STOCK_ROLES)),
):
    """Take stock off the shelf (soonest-expiring lot first), then request a restock order
    if it fell below its reorder level.
    """
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id, for_update=True)
    supply_service.use(db, current_user, supply, body)
    db.commit()
    _flag_low(db, current_user, [supply], background_tasks)
    return _respond(db, supply)


@router.post("/{supply_id}/discard", response_model=SupplyOut)
def discard_supply(
    supply_id: UUID,
    body: SupplyDiscard,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_STOCK_ROLES)),
):
    """Remove stock that was thrown out (expired or damaged), kept apart from use in the
    history, then request a restock order if it is now low.
    """
    lab = _lab(db, current_user)
    supply = supply_service.get_supply(db, lab.id, supply_id, for_update=True)
    supply_service.discard(db, current_user, supply, body)
    db.commit()
    _flag_low(db, current_user, [supply], background_tasks)
    return _respond(db, supply)
