"""Antibody stock count endpoints: the count sheet (JSON and printable PDF) and saving counts.

The rules live in ``services/stock_count_service.py``.
"""

from datetime import date

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import Lab, User, UserRole
from app.schemas.schemas import StockCountRequest, StockCountResult
from app.services import order_service
from app.services.order_email import send_order_emails
from app.services.pdf_renderer import render_antibody_count_sheet_pdf
from app.services.stock_count_service import apply_counts, count_sheet

router = APIRouter(prefix="/api/stock-count", tags=["stock-count"])

_VIEW_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH, UserRole.READ_ONLY)
_COUNT_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)


def _lab_id(user: User) -> UUID:
    """The caller's lab, refusing a super admin who hasn't picked one."""
    if not user.lab_id:
        raise HTTPException(status_code=400, detail="Select a lab to count its stock")
    return user.lab_id


@router.get("/sheet")
def get_count_sheet(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_VIEW_ROLES)),
):
    """The reagent count sheet as data: every lot with sealed vials on hand, for counting on screen."""
    return count_sheet(db, _lab_id(current_user))


@router.get("/sheet.pdf")
def get_count_sheet_pdf(
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_VIEW_ROLES)),
):
    """The reagent count sheet as a printable PDF, for counting at the fridge with a pen."""
    lab = db.query(Lab).filter(Lab.id == _lab_id(current_user)).first()
    pdf = render_antibody_count_sheet_pdf(
        count_sheet(db, lab.id), lab.name,
        pulled_by=current_user.full_name, tz=tz,
    )
    return Response(
        content=pdf, media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="AntibodyCountSheet_{date.today().isoformat()}.pdf"'},
    )


@router.post("/", response_model=StockCountResult)
def save_counts(
    body: StockCountRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_COUNT_ROLES)),
):
    """Apply a stock count. Vials not found lower stock, so the low-stock check runs afterwards."""
    _lab_id(current_user)
    changed, to_temporary, lowered = apply_counts(db, current_user, body.entries, body.note)
    if lowered:
        background_tasks.add_task(send_order_emails, order_service.flag_low_stock(db, current_user, lowered))
    return StockCountResult(counted=len(body.entries), changed=changed, to_temporary=to_temporary)
