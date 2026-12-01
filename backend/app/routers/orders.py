from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import ReagentOrder, User, UserRole
from app.schemas.schemas import (
    ReagentOrderBackorder,
    ReagentOrderCancel,
    ReagentOrderCreate,
    ReagentOrderOut,
    ReagentOrderPlace,
    ReagentOrderReceive,
    ReagentOrderReject,
    ReagentOrderUpdate,
)
from app.services import order_service

router = APIRouter(prefix="/api/orders", tags=["orders"])

_WRITERS = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)
_APPROVERS = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def _respond(db: Session, order: ReagentOrder) -> ReagentOrderOut:
    db.commit()
    db.refresh(order)
    return order_service.enrich_orders(db, [order])[0]


@router.get("/", response_model=list[ReagentOrderOut])
def list_orders(
    open_only: bool = False,
    antibody_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return order_service.list_orders(db, current_user.lab_id, open_only=open_only, antibody_id=antibody_id)


@router.get("/pending-count")
def pending_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    return {"count": order_service.pending_approval_count(db, current_user.lab_id)}


@router.post("/", response_model=ReagentOrderOut)
def create_order(
    body: ReagentOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    order = order_service.create_order(db, current_user, body)
    return _respond(db, order)


@router.patch("/{order_id}", response_model=ReagentOrderOut)
def update_order(
    order_id: UUID,
    body: ReagentOrderUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.update_order(db, current_user, order, body)
    return _respond(db, order)


@router.post("/{order_id}/approve", response_model=ReagentOrderOut)
def approve_order(
    order_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.approve_order(db, current_user, order)
    return _respond(db, order)


@router.post("/{order_id}/reject", response_model=ReagentOrderOut)
def reject_order(
    order_id: UUID,
    body: ReagentOrderReject,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.reject_order(db, current_user, order, body.rejection_note)
    return _respond(db, order)


@router.post("/{order_id}/order", response_model=ReagentOrderOut)
def place_order(
    order_id: UUID,
    body: ReagentOrderPlace,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.place_order(db, current_user, order, body)
    return _respond(db, order)


@router.post("/{order_id}/backorder", response_model=ReagentOrderOut)
def backorder_order(
    order_id: UUID,
    body: ReagentOrderBackorder,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.backorder_order(db, current_user, order, body.expected_date)
    return _respond(db, order)


@router.post("/{order_id}/cancel", response_model=ReagentOrderOut)
def cancel_order(
    order_id: UUID,
    body: ReagentOrderCancel,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.cancel_order(db, current_user, order, body.cancel_note)
    return _respond(db, order)


@router.post("/{order_id}/receive", response_model=ReagentOrderOut)
def receive_order(
    order_id: UUID,
    body: ReagentOrderReceive,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    order = order_service.get_order(db, current_user.lab_id, order_id)
    order_service.receive_against_order(db, current_user, order, body.lot_id, body.quantity)
    return _respond(db, order)
