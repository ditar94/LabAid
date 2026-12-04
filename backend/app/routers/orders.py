"""Order endpoints for the Orders page: list, request, edit, approve, reject, place,
backorder, cancel and receive, plus purchasing exports.

Role checks here are the outer gate; ``order_service`` applies the finer rules (requesters
may edit or cancel only their own pending request, and only approvers may place orders in
labs that require approval). Each change commits first and then emails the affected people
in the background, so a slow mail server never delays the page.
"""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import ReagentOrder, ReagentOrderStatus, User, UserRole
from app.schemas.schemas import (
    ReagentOrderBackorder,
    ReagentOrderCancel,
    ReagentOrderCreate,
    ReagentOrderDelivery,
    ReagentOrderOut,
    ReagentOrderPlace,
    ReagentOrderReceive,
    ReagentOrderReject,
    ReagentOrderUpdate,
)
from app.services import order_service
from app.services.csv_renderer import render_order_history_csv, render_purchasing_list_csv
from app.services.order_email import send_order_emails

router = APIRouter(prefix="/api/orders", tags=["orders"])

_WRITERS = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR, UserRole.TECH)
_APPROVERS = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def _lab_id(user: User) -> UUID:
    """The user's lab, or 400 for a super admin who hasn't picked a lab to work in."""
    if not user.lab_id:
        raise HTTPException(status_code=400, detail="Select a lab to manage its orders")
    return user.lab_id


def _respond(
    db: Session,
    order: ReagentOrder,
    actor: User,
    background_tasks: BackgroundTasks,
    prev_status: ReagentOrderStatus | None,
) -> ReagentOrderOut:
    """Commit the change, queue the emails it triggers (computed after commit so they
    describe saved state), and return the updated order.
    """
    db.commit()
    db.refresh(order)
    background_tasks.add_task(send_order_emails, order_service.notifications_for_change(db, order, actor, prev_status))
    return order_service.enrich_orders(db, [order])[0]


def _csv(content: bytes, filename: str) -> Response:
    """Return CSV bytes as a file download."""
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/", response_model=list[ReagentOrderOut])
def list_orders(
    open_only: bool = False,
    antibody_id: UUID | None = None,
    supply_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The lab's orders, newest first; optionally only open ones or those for one antibody or supply."""
    return order_service.list_orders(
        db, _lab_id(current_user), open_only=open_only, antibody_id=antibody_id, supply_id=supply_id,
    )


@router.get("/pending-count")
def pending_count(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Number of requests waiting for approval, for the Orders badge. Approvers only."""
    return {"count": order_service.pending_approval_count(db, _lab_id(current_user))}


@router.get("/purchasing-list.csv")
def purchasing_list_csv(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Download the approved orders waiting to be bought, as a list to work through with vendors."""
    rows = order_service.purchasing_list(db, _lab_id(current_user))
    return _csv(render_purchasing_list_csv(rows), f"PurchasingList_{date.today().isoformat()}.csv")


@router.get("/history.csv")
def order_history_csv(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Download the lab's order history for a date range, for budgeting and audits."""
    rows = order_service.order_history(db, _lab_id(current_user), date_from, date_to)
    return _csv(render_order_history_csv(rows), f"OrderHistory_{date.today().isoformat()}.csv")


@router.post("/", response_model=ReagentOrderOut)
def create_order(
    body: ReagentOrderCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Request an item. Approvers are emailed; in labs without approval the request is
    approved immediately.
    """
    _lab_id(current_user)
    order = order_service.create_order(db, current_user, body)
    return _respond(db, order, current_user, background_tasks, None)


@router.patch("/{order_id}", response_model=ReagentOrderOut)
def update_order(
    order_id: UUID,
    body: ReagentOrderUpdate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Edit an open order; who may edit what is enforced by ``order_service.update_order``."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.update_order(db, current_user, order, body)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/approve", response_model=ReagentOrderOut)
def approve_order(
    order_id: UUID,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Approve a request so it can be bought."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.approve_order(db, current_user, order)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/reject", response_model=ReagentOrderOut)
def reject_order(
    order_id: UUID,
    body: ReagentOrderReject,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Reject a request with a reason the requester is emailed."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.reject_order(db, current_user, order, body.rejection_note)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/order", response_model=ReagentOrderOut)
def place_order(
    order_id: UUID,
    body: ReagentOrderPlace,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Record that the order was bought (PO, vendor order number, expected date, price).
    Only approvers may do this where the lab requires approval.
    """
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.place_order(db, current_user, order, body)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/backorder", response_model=ReagentOrderOut)
def backorder_order(
    order_id: UUID,
    body: ReagentOrderBackorder,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_APPROVERS)),
):
    """Mark a placed order as backordered by the vendor, optionally with a new expected date."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.backorder_order(db, current_user, order, body.expected_date)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/cancel", response_model=ReagentOrderOut)
def cancel_order(
    order_id: UUID,
    body: ReagentOrderCancel,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Cancel an open order; requesters may cancel their own pending request."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.cancel_order(db, current_user, order, body.cancel_note)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/receive", response_model=ReagentOrderOut)
def receive_order(
    order_id: UUID,
    body: ReagentOrderReceive,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Count vials from an existing lot against the order."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.receive_against_order(db, current_user, order, body.lot_id, body.quantity)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.post("/{order_id}/deliveries", response_model=ReagentOrderOut)
def receive_delivery(
    order_id: UUID,
    body: ReagentOrderDelivery,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Receive vials for this order into inventory (new or existing lot) and count them toward it."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    prev_status = order.status
    order_service.receive_delivery(db, current_user, order, body)
    return _respond(db, order, current_user, background_tasks, prev_status)


@router.delete("/{order_id}/receipts/{receipt_id}", response_model=ReagentOrderOut)
def undo_receipt(
    order_id: UUID,
    receipt_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITERS)),
):
    """Undo counting a delivery toward this order. Sends no email."""
    order = order_service.get_order(db, _lab_id(current_user), order_id)
    order_service.undo_receipt(db, current_user, order, receipt_id)
    db.commit()
    db.refresh(order)
    return order_service.enrich_orders(db, [order])[0]
