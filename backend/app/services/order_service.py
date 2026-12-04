"""Reagent and supply ordering: the request, approve, place, receive lifecycle and low-stock
flagging.

An order moves REQUESTED -> APPROVED -> ORDERED (-> BACKORDERED) -> RECEIVED, or ends
REJECTED or CANCELLED. Labs can turn approval off, in which case requests are approved as
they are made. Nothing here contacts a vendor: "placing" records that someone in the lab
bought it (PO number, vendor order number, expected date). Low stock never orders by itself
either; it adds a Requested order for an approver to act on. Every change is audited, and
the emails each change triggers are returned for the router to send after commit.
"""

import logging
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.models.models import (
    Antibody,
    AuditLog,
    Lab,
    Lot,
    QCStatus,
    ReagentOrder,
    ReagentOrderDocument,
    ReagentOrderReceipt,
    ReagentOrderStatus,
    Supply,
    SupplyBatch,
    User,
    UserRole,
    Vial,
    VialStatus,
)
from app.schemas.schemas import (
    ReagentOrderCreate,
    ReagentOrderDelivery,
    ReagentOrderOut,
    ReagentOrderPlace,
    ReagentOrderReceiptOut,
    ReagentOrderUpdate,
)
from app.services import antibody_service, supply_service
from app.services.audit import is_support, log_audit, snapshot_antibody, snapshot_lot, snapshot_reagent_order
from app.services.labels import antibody_label
from app.services.order_email import (
    OrderEmail,
    order_low_stock_email,
    order_ready_email,
    order_requested_email,
    order_status_email,
)
from app.services.object_storage import object_storage
from app.services.stock_levels import fill_to_max
from app.services.vial_service import receive_vials, received_expiry_note, require_expiration_date

OPEN_STATUSES = (
    ReagentOrderStatus.REQUESTED,
    ReagentOrderStatus.APPROVED,
    ReagentOrderStatus.ORDERED,
    ReagentOrderStatus.BACKORDERED,
)
RECEIVABLE_STATUSES = (
    ReagentOrderStatus.APPROVED,
    ReagentOrderStatus.ORDERED,
    ReagentOrderStatus.BACKORDERED,
)
APPROVER_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)
# Audit note on a reagent added through "+ New reagent" while ordering; marks it as the order's own.
NEW_REAGENT_NOTE = "Added with an order"

logger = logging.getLogger(__name__)


def _now() -> datetime:
    """Current time in UTC; one place so timestamps on an order's stages are comparable."""
    return datetime.now(timezone.utc)


def is_approver(user: User) -> bool:
    """Whether this user's role may approve, reject and place orders (supervisor and above)."""
    return user.role in APPROVER_ROLES


def _approval_required(db: Session, lab_id: UUID) -> bool:
    """Whether the lab requires an approver to sign off on requests. On unless the lab
    turned it off; a missing lab is treated as requiring it.
    """
    lab = db.query(Lab).filter(Lab.id == lab_id).first()
    return (lab.settings or {}).get("order_approval_required", True) if lab else True


def can_place_orders(db: Session, user: User) -> bool:
    """Approvers place orders; in a lab that turned approval off, so does anyone who can request one."""
    return is_approver(user) or not _approval_required(db, user.lab_id)


def _audit(db: Session, user: User, order: ReagentOrder, action: str, before: dict | None, note: str | None = None):
    """Write an audit row for an order change, with the order's state before and after."""
    log_audit(
        db,
        lab_id=order.lab_id,
        user_id=user.id,
        action=action,
        entity_type="reagent_order",
        entity_id=order.id,
        before_state=before,
        after_state=snapshot_reagent_order(order),
        note=note,
        is_support_action=is_support(user),
    )


def _get_antibody(db: Session, lab_id: UUID, antibody_id: UUID) -> Antibody:
    """Load an antibody in this lab, or 404 so an order can't point at another lab's reagent."""
    ab = db.query(Antibody).filter(Antibody.id == antibody_id, Antibody.lab_id == lab_id).first()
    if not ab:
        raise HTTPException(status_code=404, detail="Antibody not found")
    return ab


def _order_units(order: ReagentOrder, count: int) -> str:
    """'3 vials' for antibody orders, '3 cases' (or boxes) for supply orders."""
    unit = "vial"
    if order.supply_id and order.supply:
        unit = order.supply.package_name if order.units_per_package else order.supply.unit_name
    return f"{count} {supply_service.pluralize(unit, count)}"


def get_order(db: Session, lab_id: UUID, order_id: UUID) -> ReagentOrder:
    """Load an order in this lab, or 404. Callers pass the lab from the signed-in user,
    never from the request.
    """
    order = (
        db.query(ReagentOrder)
        .filter(ReagentOrder.id == order_id, ReagentOrder.lab_id == lab_id)
        .first()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


def _require_status(order: ReagentOrder, *allowed: ReagentOrderStatus):
    """Refuse (400) an action that isn't allowed from the order's current status, such as
    approving one already placed.
    """
    if order.status not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"Order is {order.status.value} and cannot be changed this way",
        )


def list_orders(
    db: Session,
    lab_id: UUID,
    *,
    open_only: bool = False,
    antibody_id: UUID | None = None,
    supply_id: UUID | None = None,
) -> list[ReagentOrderOut]:
    """The lab's orders, newest first, with names and counts filled in for the Orders page.
    Optionally only open ones, or only those for one antibody or supply (the order history
    on an inventory card).
    """
    q = (
        db.query(ReagentOrder)
        .options(selectinload(ReagentOrder.receipts))
        .filter(ReagentOrder.lab_id == lab_id)
    )
    if open_only:
        q = q.filter(ReagentOrder.status.in_(OPEN_STATUSES))
    if antibody_id:
        q = q.filter(ReagentOrder.antibody_id == antibody_id)
    if supply_id:
        q = q.filter(ReagentOrder.supply_id == supply_id)
    orders = q.order_by(ReagentOrder.created_at.desc()).all()
    return enrich_orders(db, orders)


def delete_lab_orders(db: Session, lab_id: UUID) -> None:
    """Hard-delete a lab's orders, receipts and order documents (and the documents' stored files).

    Run before deleting the lab's lots, antibodies or users, which these rows reference.
    """
    docs = db.query(ReagentOrderDocument).filter(ReagentOrderDocument.lab_id == lab_id).all()
    if object_storage.enabled:
        for doc in docs:
            try:
                object_storage.delete(doc.file_path)
            except Exception:
                logger.warning("Failed to delete order document blob: %s", doc.file_path)
    db.query(ReagentOrderDocument).filter(ReagentOrderDocument.lab_id == lab_id).delete(synchronize_session=False)
    lab_order_ids = select(ReagentOrder.id).where(ReagentOrder.lab_id == lab_id)
    db.query(ReagentOrderReceipt).filter(ReagentOrderReceipt.order_id.in_(lab_order_ids)).delete(synchronize_session=False)
    db.query(ReagentOrder).filter(ReagentOrder.lab_id == lab_id).delete(synchronize_session=False)


def pending_approval_count(db: Session, lab_id: UUID) -> int:
    """How many requests are waiting for an approver; drives the badge on the Orders menu item."""
    return (
        db.query(ReagentOrder)
        .filter(ReagentOrder.lab_id == lab_id, ReagentOrder.status == ReagentOrderStatus.REQUESTED)
        .count()
    )


def enrich_orders(db: Session, orders: list[ReagentOrder]) -> list[ReagentOrderOut]:
    """Turn order rows into API responses with the people, lots, reagent and supply names
    and document counts filled in.

    Loads each kind of related row in one query for the whole list rather than one per
    order, so the Orders page stays fast as a lab's history grows.
    """
    user_ids = set()
    lot_ids = set()
    batch_ids = set()
    for o in orders:
        user_ids |= {uid for uid in (o.requested_by, o.approved_by, o.ordered_by) if uid}
        for r in o.receipts:
            user_ids.add(r.received_by)
            if r.lot_id:
                lot_ids.add(r.lot_id)
            if r.supply_batch_id:
                batch_ids.add(r.supply_batch_id)
    users = {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()} if user_ids else {}
    lots = {lot.id: lot for lot in db.query(Lot).filter(Lot.id.in_(lot_ids)).all()} if lot_ids else {}
    order_ids = [o.id for o in orders]
    doc_counts = dict(
        db.query(ReagentOrderDocument.order_id, func.count(ReagentOrderDocument.id))
        .filter(ReagentOrderDocument.order_id.in_(order_ids), ReagentOrderDocument.is_deleted.is_(False))
        .group_by(ReagentOrderDocument.order_id)
        .all()
    ) if order_ids else {}
    ab_ids = {o.antibody_id for o in orders if o.antibody_id}
    abs_ = {a.id: a for a in db.query(Antibody).filter(Antibody.id.in_(ab_ids)).all()} if ab_ids else {}
    supply_ids = {o.supply_id for o in orders if o.supply_id}
    supplies = {s.id: s for s in db.query(Supply).filter(Supply.id.in_(supply_ids)).all()} if supply_ids else {}
    batch_lots = (
        dict(db.query(SupplyBatch.id, SupplyBatch.lot_number).filter(SupplyBatch.id.in_(batch_ids)).all())
        if batch_ids else {}
    )

    def receipt_lot(r) -> str | None:
        if r.lot_id:
            return lots[r.lot_id].lot_number if r.lot_id in lots else None
        return batch_lots.get(r.supply_batch_id)

    def name(uid):
        u = users.get(uid) if uid else None
        return u.full_name if u else None

    out = []
    for o in orders:
        supply = supplies.get(o.supply_id)
        out.append(ReagentOrderOut(
            id=o.id,
            lab_id=o.lab_id,
            antibody_id=o.antibody_id,
            antibody_label=antibody_label(abs_.get(o.antibody_id)),
            supply_id=o.supply_id,
            supply_label=supply.name if supply else None,
            supply_unit_name=supply.unit_name if supply else None,
            supply_package_name=supply.package_name if supply and o.units_per_package else None,
            units_per_package=o.units_per_package,
            item_name=o.item_name,
            vendor=o.vendor,
            catalog_number=o.catalog_number,
            quantity=o.quantity,
            quantity_received=o.quantity_received,
            unit_price=o.unit_price,
            cost_center=o.cost_center,
            notes=o.notes,
            status=o.status,
            requested_by=o.requested_by,
            requested_by_name=name(o.requested_by),
            approved_by=o.approved_by,
            approved_by_name=name(o.approved_by),
            approved_at=o.approved_at,
            rejection_note=o.rejection_note,
            ordered_by=o.ordered_by,
            ordered_by_name=name(o.ordered_by),
            ordered_at=o.ordered_at,
            po_number=o.po_number,
            vendor_order_number=o.vendor_order_number,
            expected_date=o.expected_date,
            received_at=o.received_at,
            cancelled_at=o.cancelled_at,
            cancel_note=o.cancel_note,
            created_at=o.created_at,
            document_count=doc_counts.get(o.id, 0),
            receipts=[
                ReagentOrderReceiptOut(
                    id=r.id,
                    lot_id=r.lot_id,
                    lot_number=receipt_lot(r),
                    quantity=r.quantity,
                    received_by=r.received_by,
                    received_by_name=name(r.received_by),
                    received_at=r.received_at,
                )
                for r in o.receipts
            ],
        ))
    return out


def last_unit_price(db: Session, lab_id: UUID, *, antibody_id: UUID | None = None, supply_id: UUID | None = None):
    """The price on the item's most recent priced order, or None.

    New orders start from it so the spend report has a price without anyone
    typing it again; reagent prices rarely change between orders, and whoever
    places the order can correct it.
    """
    if not antibody_id and not supply_id:
        return None
    q = db.query(ReagentOrder.unit_price).filter(
        ReagentOrder.lab_id == lab_id,
        ReagentOrder.unit_price.isnot(None),
        ReagentOrder.status.notin_((ReagentOrderStatus.REJECTED, ReagentOrderStatus.CANCELLED)),
    )
    q = q.filter(ReagentOrder.antibody_id == antibody_id) if antibody_id else q.filter(ReagentOrder.supply_id == supply_id)
    row = q.order_by(ReagentOrder.created_at.desc()).first()
    return row.unit_price if row else None


def create_order(db: Session, user: User, body: ReagentOrderCreate) -> ReagentOrder:
    """Request an order, approve it when the lab or the user's role allows, and record it as placed if asked.

    A reagent the lab doesn't stock yet (``new_antibody``) is added to
    inventory first, so it shows up on the inventory list, gets low-stock
    alerts and can be scanned and received like any other. Techs may add
    one this way because the order itself still goes through approval.
    """
    if body.mark_ordered and not can_place_orders(db, user):
        raise HTTPException(status_code=403, detail="Your lab requires approval before an order is placed")
    vendor = body.vendor
    catalog_number = body.catalog_number
    antibody_id = body.antibody_id
    supply = None
    if body.supply_id:
        if not supply_service.supplies_enabled(db.get(Lab, user.lab_id)):
            raise HTTPException(status_code=403, detail="Supplies are turned off for this lab")
        supply = supply_service.get_supply(db, user.lab_id, body.supply_id)
    if supply:
        vendor = vendor or supply.vendor
        catalog_number = catalog_number or supply.catalog_number
    ab = None
    if body.new_antibody:
        ab = antibody_service.create_antibody(db, user.lab_id, user, body.new_antibody, note=NEW_REAGENT_NOTE)
        antibody_id = ab.id
    elif antibody_id:
        ab = _get_antibody(db, user.lab_id, antibody_id)
    if ab:
        vendor = vendor or ab.vendor
        catalog_number = catalog_number or ab.catalog_number

    order = ReagentOrder(
        lab_id=user.lab_id,
        antibody_id=antibody_id,
        supply_id=supply.id if supply else None,
        units_per_package=pack_size(supply),
        item_name=body.item_name.strip() if body.item_name else None,
        vendor=vendor,
        catalog_number=catalog_number,
        quantity=body.quantity,
        unit_price=body.unit_price if body.unit_price is not None else last_unit_price(
            db, user.lab_id, antibody_id=antibody_id, supply_id=supply.id if supply else None,
        ),
        cost_center=body.cost_center,
        notes=body.notes,
        status=ReagentOrderStatus.REQUESTED,
        requested_by=user.id,
    )
    db.add(order)
    db.flush()
    _audit(db, user, order, "reagent_order.requested", None)

    if is_approver(user) or not _approval_required(db, user.lab_id):
        _approve(db, user, order, note="Auto-approved")
    if body.mark_ordered:
        _place(db, user, order, body.po_number, body.vendor_order_number, body.expected_date)
    return order


def pack_size(supply: Supply | None) -> int | None:
    """Units per ordered pack for a supply bought in packs; None when it's ordered by the unit."""
    if supply and supply.package_name and supply.units_per_package > 1:
        return supply.units_per_package
    return None


def antibody_reorder_quantity(ab: Antibody, in_stock: int) -> int:
    """Vials a low-stock request for an antibody asks for.

    Its Order Quantity when set. Otherwise, with a max stock set, enough to
    bring sealed stock back up to the max (the usual min/max way a lab
    restocks); failing both, its reorder point.
    """
    return ab.reorder_quantity or fill_to_max(in_stock, ab.max_stock) or ab.low_stock_threshold


def supply_reorder_quantity(supply: Supply, in_stock: int) -> int:
    """Packs a low-stock request for a supply asks for.

    Its Order Quantity when set. Otherwise, with a max stock set, the whole
    packs that fit under the max (at least one); failing both, enough packs
    to cover the reorder level.
    """
    pack = pack_size(supply) or 1
    if supply.reorder_quantity:
        return supply.reorder_quantity
    to_max = fill_to_max(in_stock, supply.max_stock)
    if to_max is not None:
        return max(1, to_max // pack)
    return max(1, -(-supply.low_stock_threshold // pack))


def update_order(db: Session, user: User, order: ReagentOrder, body: ReagentOrderUpdate) -> ReagentOrder:
    """Edit an open order's details.

    A requester may edit their own request until it is approved; approvers may edit any open
    order. Quantity can't drop below what already arrived, and the antibody can't change
    once vials were received, so receipts always match the order. Lowering the quantity to
    what arrived closes the order as received.
    """
    is_own_request = order.requested_by == user.id and order.status == ReagentOrderStatus.REQUESTED
    if not (is_own_request or (is_approver(user) and order.status in OPEN_STATUSES)):
        raise HTTPException(status_code=403, detail="You can't edit this order")

    before = snapshot_reagent_order(order)
    updates = body.model_dump(exclude_unset=True)
    if updates.get("antibody_id"):
        _get_antibody(db, order.lab_id, updates["antibody_id"])
    if "quantity" in updates and updates["quantity"] is None:
        del updates["quantity"]
    if updates.get("quantity") is not None and updates["quantity"] < order.quantity_received:
        raise HTTPException(status_code=400, detail=f"{_order_units(order, order.quantity_received)} were already received")
    if updates.get("antibody_id") and order.supply_id:
        raise HTTPException(status_code=400, detail="This order is for a supply, not an antibody")
    if "antibody_id" in updates and updates["antibody_id"] != order.antibody_id and order.quantity_received > 0:
        raise HTTPException(status_code=400, detail="The antibody can't change after vials were received")
    for field, value in updates.items():
        setattr(order, field, value)
    # Lowering the quantity to what already arrived means nothing more is coming.
    if order.quantity_received > 0 and order.quantity_received >= order.quantity:
        order.status = ReagentOrderStatus.RECEIVED
        order.received_at = _now()
    if not order.antibody_id and not order.supply_id and not (order.item_name and order.item_name.strip()):
        raise HTTPException(status_code=400, detail="Choose an antibody or enter an item name")
    _audit(db, user, order, "reagent_order.updated", before)
    return order


def _approve(db: Session, user: User, order: ReagentOrder, note: str | None = None):
    """Mark an order approved by this user. Shared by manual approval and by labs that
    approve requests automatically.
    """
    before = snapshot_reagent_order(order)
    order.status = ReagentOrderStatus.APPROVED
    order.approved_by = user.id
    order.approved_at = _now()
    _audit(db, user, order, "reagent_order.approved", before, note)


def approve_order(db: Session, user: User, order: ReagentOrder) -> ReagentOrder:
    """Approve a request so it can be placed with the vendor."""
    _require_status(order, ReagentOrderStatus.REQUESTED)
    _approve(db, user, order)
    return order


def reject_order(db: Session, user: User, order: ReagentOrder, note: str) -> ReagentOrder:
    """Reject a request with a reason the requester will see, and archive a reagent that was
    created only for this request.
    """
    _require_status(order, ReagentOrderStatus.REQUESTED)
    if not note or not note.strip():
        raise HTTPException(status_code=400, detail="Rejection reason is required")
    before = snapshot_reagent_order(order)
    order.status = ReagentOrderStatus.REJECTED
    order.approved_by = user.id
    order.approved_at = _now()
    order.rejection_note = note.strip()
    _audit(db, user, order, "reagent_order.rejected", before, order.rejection_note)
    _archive_unused_new_reagent(db, user, order)
    return order


def _place(db: Session, user: User, order: ReagentOrder, po_number, vendor_order_number, expected_date, unit_price=None):
    """Record that the order was bought: status ORDERED plus the PO, vendor order number,
    expected date and price when given.

    The first person to place it is kept as the buyer, so re-saving the details later
    doesn't change who ordered it.
    """
    before = snapshot_reagent_order(order)
    # The buyer sees the price on the quote or cart when placing, so it can be confirmed in the same step.
    if unit_price is not None:
        order.unit_price = unit_price
    order.status = ReagentOrderStatus.ORDERED
    if not order.ordered_at:
        order.ordered_by = user.id
        order.ordered_at = _now()
    if po_number is not None:
        order.po_number = po_number.strip() or None
    if vendor_order_number is not None:
        order.vendor_order_number = vendor_order_number.strip() or None
    if expected_date is not None:
        order.expected_date = expected_date
    _audit(db, user, order, "reagent_order.ordered", before)


def place_order(db: Session, user: User, order: ReagentOrder, body: ReagentOrderPlace) -> ReagentOrder:
    """Record that the order was placed with the vendor (or is back in stock after a backorder).

    An approver can place a request that is still waiting for approval; it is
    approved in the same step, so the person who orders doesn't click twice.
    """
    if not can_place_orders(db, user):
        raise HTTPException(status_code=403, detail="Only a supervisor or admin can mark orders as placed")
    _require_status(order, ReagentOrderStatus.REQUESTED, ReagentOrderStatus.APPROVED, ReagentOrderStatus.BACKORDERED)
    if order.status == ReagentOrderStatus.REQUESTED:
        if not is_approver(user):
            raise HTTPException(status_code=403, detail="This request needs approval first")
        _approve(db, user, order)
    _place(db, user, order, body.po_number, body.vendor_order_number, body.expected_date, body.unit_price)
    return order


def backorder_order(db: Session, user: User, order: ReagentOrder, expected_date) -> ReagentOrder:
    """Mark a placed order as backordered by the vendor, optionally with a new expected date."""
    _require_status(order, ReagentOrderStatus.ORDERED)
    before = snapshot_reagent_order(order)
    order.status = ReagentOrderStatus.BACKORDERED
    if expected_date is not None:
        order.expected_date = expected_date
    _audit(db, user, order, "reagent_order.backordered", before)
    return order


def cancel_order(db: Session, user: User, order: ReagentOrder, note: str | None) -> ReagentOrder:
    """Cancel an open order. Requesters may cancel their own request before approval;
    approvers may cancel any open order. Archives a reagent created only for this order.
    """
    _require_status(order, *OPEN_STATUSES)
    is_own_request = order.requested_by == user.id and order.status == ReagentOrderStatus.REQUESTED
    if not (is_own_request or is_approver(user)):
        raise HTTPException(status_code=403, detail="You can't cancel this order")
    before = snapshot_reagent_order(order)
    order.status = ReagentOrderStatus.CANCELLED
    order.cancelled_by = user.id
    order.cancelled_at = _now()
    order.cancel_note = note.strip() if note and note.strip() else None
    _audit(db, user, order, "reagent_order.cancelled", before, order.cancel_note)
    _archive_unused_new_reagent(db, user, order)
    return order


def _archive_unused_new_reagent(db: Session, user: User, order: ReagentOrder) -> None:
    """Archive a reagent that was added with this order once the order is rejected or cancelled.

    Without this, a refused request for a new reagent would leave an empty
    reagent on the inventory list with a low-stock alert. It only applies when
    the reagent was created with an order ("+ New reagent"), has no lots, and
    no other order is open for it. Archiving is reversible from Inventory and
    is audited as antibody.archived.
    """
    if not order.antibody_id:
        return
    created_with_order = (
        db.query(AuditLog.id)
        .filter(
            AuditLog.lab_id == order.lab_id,
            AuditLog.entity_id == order.antibody_id,
            AuditLog.action == "antibody.created",
            AuditLog.note == NEW_REAGENT_NOTE,
        )
        .first()
    )
    if not created_with_order:
        return
    has_lots = db.query(Lot.id).filter(Lot.lab_id == order.lab_id, Lot.antibody_id == order.antibody_id).first()
    other_open = (
        db.query(ReagentOrder.id)
        .filter(
            ReagentOrder.lab_id == order.lab_id,
            ReagentOrder.antibody_id == order.antibody_id,
            ReagentOrder.id != order.id,
            ReagentOrder.status.in_(OPEN_STATUSES),
        )
        .first()
    )
    ab = _get_antibody(db, order.lab_id, order.antibody_id)
    if has_lots or other_open or not ab.is_active:
        return
    before = snapshot_antibody(ab)
    ab.is_active = False
    log_audit(
        db,
        lab_id=ab.lab_id,
        user_id=user.id,
        action="antibody.archived",
        entity_type="antibody",
        entity_id=ab.id,
        before_state=before,
        after_state=snapshot_antibody(ab),
        note=f"Its order was {order.status.value}, so the new reagent added with it was archived",
        is_support_action=is_support(user),
    )


def receive_against_order(db: Session, user: User, order: ReagentOrder, lot_id: UUID, quantity: int) -> ReagentOrder:
    # Lock the row so two receipts at once can't both pass the outstanding-quantity check.
    """Count vials of an existing lot against the order, and close it once everything
    ordered has arrived.

    Used when the vials were registered as a lot first (for example by scanning) and the
    receiver then links them to the order. The lot must belong to the order's antibody; an
    order made by item name alone adopts the lot's antibody.
    """
    db.refresh(order, with_for_update=True)
    _require_status(order, *RECEIVABLE_STATUSES)
    if order.supply_id:
        raise HTTPException(status_code=400, detail="This order is for a supply. Receive it from the order instead.")
    remaining = order.quantity - order.quantity_received
    if quantity > remaining:
        raise HTTPException(status_code=400, detail=f"Only {remaining} more vials are expected on this order")
    lot = db.query(Lot).filter(Lot.id == lot_id, Lot.lab_id == order.lab_id).first()
    if not lot:
        raise HTTPException(status_code=404, detail="Lot not found")
    if order.antibody_id and lot.antibody_id != order.antibody_id:
        raise HTTPException(status_code=400, detail="This lot is for a different antibody than the order")

    before = snapshot_reagent_order(order)
    if not order.antibody_id:
        order.antibody_id = lot.antibody_id
    db.add(ReagentOrderReceipt(order_id=order.id, lot_id=lot.id, quantity=quantity, received_by=user.id))
    order.quantity_received += quantity
    if order.quantity_received >= order.quantity:
        order.status = ReagentOrderStatus.RECEIVED
        order.received_at = _now()
    _audit(
        db, user, order, "reagent_order.received", before,
        f"{quantity} received into lot {lot.lot_number} ({order.quantity_received}/{order.quantity})",
    )
    return order


def _require_receivable_lot(lot: Lot) -> None:
    """Refuse adding vials to a lot that can't be used, so a delivery never lands where it won't count as stock."""
    reason = None
    if lot.is_archived:
        reason = "is archived"
    elif lot.qc_status == QCStatus.FAILED:
        reason = "failed QC"
    elif lot.expiration_date and lot.expiration_date < date.today():
        reason = "has expired"
    if reason:
        raise HTTPException(
            status_code=400,
            detail=f"Lot {lot.lot_number} {reason}, so new vials can't be added to it. Check the lot number on the vial.",
        )


def _delivery_lot(db: Session, user: User, antibody_id: UUID, body: ReagentOrderDelivery) -> Lot:
    """The lot a delivery goes into: the one chosen, or a lot with the typed number, created if new.

    Typing a lot number the antibody already has reuses that lot, because a
    second delivery of the same lot is common and two lots with one number
    would split its stock and QC.
    """
    if body.lot_id:
        lot = db.query(Lot).filter(Lot.id == body.lot_id, Lot.lab_id == user.lab_id).first()
        if not lot:
            raise HTTPException(status_code=404, detail="Lot not found")
        if lot.antibody_id != antibody_id:
            raise HTTPException(status_code=400, detail="This lot is for a different antibody than the order")
        _require_receivable_lot(lot)
        return lot

    lot_number = body.lot_number.strip()
    lot = (
        db.query(Lot)
        .filter(Lot.lab_id == user.lab_id, Lot.antibody_id == antibody_id, Lot.lot_number == lot_number)
        .first()
    )
    if lot:
        _require_receivable_lot(lot)
        return lot
    require_expiration_date(body.expiration_date, body.no_expiration_date)
    lot = Lot(
        lab_id=user.lab_id,
        antibody_id=antibody_id,
        lot_number=lot_number,
        vendor_barcode=(body.vendor_barcode or "").strip() or None,
        expiration_date=body.expiration_date,
    )
    db.add(lot)
    db.flush()
    log_audit(
        db,
        lab_id=user.lab_id,
        user_id=user.id,
        action="lot.created",
        entity_type="lot",
        entity_id=lot.id,
        after_state=snapshot_lot(lot),
        note=received_expiry_note(body.expiration_date, body.no_expiration_date) or "Received against an order",
        is_support_action=is_support(user),
    )
    return lot


def receive_delivery(db: Session, user: User, order: ReagentOrder, body: ReagentOrderDelivery) -> ReagentOrder:
    """Receive an order's vials into inventory and count them toward the order, in one step.

    Creates the lot when it is new (expiry rules as on Scan / Search),
    adds the sealed vials to storage, and records the receipt, so the
    stock shows up in inventory the moment the order is received. All of
    it saves together or not at all. The caller commits.
    """
    db.refresh(order, with_for_update=True)
    _require_status(order, *RECEIVABLE_STATUSES)
    remaining = order.quantity - order.quantity_received
    if body.quantity > remaining:
        raise HTTPException(status_code=400, detail=f"Only {_order_units(order, remaining)} more are expected on this order")
    if order.supply_id:
        return _receive_supply_delivery(db, user, order, body)
    if not body.lot_id and not (body.lot_number and body.lot_number.strip()):
        raise HTTPException(status_code=422, detail="Choose a lot or enter the new lot number")

    antibody_id = order.antibody_id or body.antibody_id
    if not antibody_id:
        raise HTTPException(status_code=400, detail="Choose which antibody these vials are")
    _get_antibody(db, user.lab_id, antibody_id)
    lot = _delivery_lot(db, user, antibody_id, body)
    receive_vials(
        db, lot_id=lot.id, quantity=body.quantity, storage_unit_id=body.storage_unit_id, user=user, commit=False,
    )

    before = snapshot_reagent_order(order)
    order.antibody_id = antibody_id
    db.add(ReagentOrderReceipt(order_id=order.id, lot_id=lot.id, quantity=body.quantity, received_by=user.id))
    order.quantity_received += body.quantity
    if order.quantity_received >= order.quantity:
        order.status = ReagentOrderStatus.RECEIVED
        order.received_at = _now()
    _audit(
        db, user, order, "reagent_order.received", before,
        f"{body.quantity} received into lot {lot.lot_number} ({order.quantity_received}/{order.quantity})",
    )
    return order


def _receive_supply_delivery(db: Session, user: User, order: ReagentOrder, body: ReagentOrderDelivery) -> ReagentOrder:
    """Put a supply order's packs on the shelf: 2 cases of 10 boxes add 20 boxes.

    Uses the pack size recorded on the order, so a later change to the
    supply's pack size doesn't change what this order delivers.
    """
    supply = supply_service.get_supply(db, order.lab_id, order.supply_id, for_update=True)
    units = body.quantity * (order.units_per_package or 1)
    note = f"Order {order.po_number}" if order.po_number else "Received against an order"
    batch = supply_service.receive_units(
        db, user, supply, units, body.lot_number, body.expiration_date, body.no_expiration_date, note,
    )
    before = snapshot_reagent_order(order)
    db.add(ReagentOrderReceipt(
        order_id=order.id, supply_batch_id=batch.id, quantity=body.quantity, received_by=user.id,
    ))
    order.quantity_received += body.quantity
    if order.quantity_received >= order.quantity:
        order.status = ReagentOrderStatus.RECEIVED
        order.received_at = _now()
    received = _order_units(order, body.quantity)
    if order.units_per_package:
        received += f" ({units} {supply_service.pluralize(supply.unit_name, units)})"
    _audit(
        db, user, order, "reagent_order.received", before,
        f"{received} received into stock ({order.quantity_received}/{order.quantity})",
    )
    return order


def undo_receipt(db: Session, user: User, order: ReagentOrder, receipt_id: UUID) -> ReagentOrder:
    """Stop counting one delivery toward an order, for when vials were matched to the wrong order.

    Only the person who recorded the receipt or an approver can undo it. The
    vials stay in inventory; only the order's count goes back down. An order
    that this receipt completed reopens as Ordered (or Approved if it was
    never marked ordered). Audited as reagent_order.receipt_undone.
    """
    db.refresh(order, with_for_update=True)
    _require_status(order, *RECEIVABLE_STATUSES, ReagentOrderStatus.RECEIVED)
    receipt = (
        db.query(ReagentOrderReceipt)
        .filter(ReagentOrderReceipt.id == receipt_id, ReagentOrderReceipt.order_id == order.id)
        .first()
    )
    if not receipt:
        raise HTTPException(status_code=404, detail="Receipt not found")
    if receipt.received_by != user.id and not is_approver(user):
        raise HTTPException(status_code=403, detail="Only the person who recorded this delivery or a supervisor can undo it")

    before = snapshot_reagent_order(order)
    if receipt.lot_id:
        lot = db.query(Lot).filter(Lot.id == receipt.lot_id, Lot.lab_id == order.lab_id).first()
        source = f"lot {lot.lot_number if lot else '?'}"
    else:
        source = "supply stock"
    order.quantity_received -= receipt.quantity
    if order.status == ReagentOrderStatus.RECEIVED:
        order.status = ReagentOrderStatus.ORDERED if order.ordered_at else ReagentOrderStatus.APPROVED
        order.received_at = None
    db.delete(receipt)
    _audit(
        db, user, order, "reagent_order.receipt_undone", before,
        f"{receipt.quantity} from {source} no longer counted ({order.quantity_received}/{order.quantity})",
    )
    return order


def _item_label(db: Session, order: ReagentOrder) -> str:
    """The name to show for an order in emails: the supply name, the reagent's label, or the
    free-text item name.
    """
    if order.supply_id:
        supply = db.query(Supply).filter(Supply.id == order.supply_id, Supply.lab_id == order.lab_id).first()
        return supply.name if supply else order.item_name or "Unnamed item"
    if order.antibody_id:
        ab = db.query(Antibody).filter(Antibody.id == order.antibody_id, Antibody.lab_id == order.lab_id).first()
        return antibody_label(ab) or order.item_name or "Unnamed item"
    return order.item_name or "Unnamed item"


def _approvers_to_notify(db: Session, order: ReagentOrder, actor: User) -> list[User]:
    """Active lab admins and supervisors to email about an order, except the person who made the change."""
    return (
        db.query(User)
        .filter(
            User.lab_id == order.lab_id,
            User.is_active.is_(True),
            User.role.in_((UserRole.LAB_ADMIN, UserRole.SUPERVISOR)),
            User.id != actor.id,
        )
        .all()
    )


def notifications_for_change(
    db: Session, order: ReagentOrder, actor: User, prev_status: ReagentOrderStatus | None,
) -> list[OrderEmail]:
    """Emails to send after an order changed; prev_status is None for a new order.

    Approvers hear about new orders: requests waiting for approval, and orders
    from non-approvers that went straight to approved because the lab turned
    approval off (someone still has to place them). The requester hears about
    every later status change made by someone else.
    """
    if order.status == prev_status:
        return []
    # Demo labs are used by anonymous visitors trying the app; their orders never email anyone.
    if db.query(Lab.is_demo).filter(Lab.id == order.lab_id).scalar():
        return []
    item = _item_label(db, order)
    if prev_status is None:
        if order.status == ReagentOrderStatus.REQUESTED:
            build = order_requested_email
        elif order.status == ReagentOrderStatus.APPROVED and not is_approver(actor):
            build = order_ready_email
        else:
            return []
        return [build(u.email, item, order.quantity, actor.full_name) for u in _approvers_to_notify(db, order, actor)]

    if order.requested_by == actor.id:
        return []
    requester = (
        db.query(User)
        .filter(User.id == order.requested_by, User.lab_id == order.lab_id, User.is_active.is_(True))
        .first()
    )
    if not requester:
        return []
    details = {
        ReagentOrderStatus.APPROVED: None,
        ReagentOrderStatus.REJECTED: f"Reason: {order.rejection_note}",
        ReagentOrderStatus.ORDERED: f"Expected {order.expected_date.isoformat()}" if order.expected_date else None,
        ReagentOrderStatus.BACKORDERED: f"New expected date {order.expected_date.isoformat()}" if order.expected_date else None,
        ReagentOrderStatus.RECEIVED: None,
        ReagentOrderStatus.CANCELLED: f"Reason: {order.cancel_note}" if order.cancel_note else None,
    }
    if order.status not in details:
        return []
    return [order_status_email(requester.email, item, order.quantity, order.status.value, details[order.status])]


def antibody_ids_for_lots(db: Session, lab_id: UUID, lot_ids) -> set[UUID]:
    """The antibodies that own these lots, for a reorder check after their stock changed."""
    ids = set(lot_ids)
    if not ids:
        return set()
    rows = db.query(Lot.antibody_id).filter(Lot.lab_id == lab_id, Lot.id.in_(ids)).all()
    return {r.antibody_id for r in rows}


def usable_lot_filters(today: date) -> tuple:
    """Filters for lots whose sealed vials count as usable stock.

    A lot counts while it is not archived, has not failed QC (pending lots
    count, since they are normally approved), and has not passed its
    expiration date. The low-stock endpoint, the inventory and dashboard
    badges and the reorder flag all use this rule, so they agree.
    """
    return (
        Lot.is_archived.is_(False),
        Lot.qc_status.in_((QCStatus.PENDING, QCStatus.APPROVED)),
        or_(Lot.expiration_date.is_(None), Lot.expiration_date >= today),
    )


def low_stock_antibodies(db: Session, lab_id: UUID, today: date) -> list[Antibody]:
    """Active reagents under either reorder level, counting usable sealed vials.

    ``low_stock_threshold`` compares with all usable sealed vials and
    ``approved_low_threshold`` with those from QC-approved lots only.
    """
    # Usable sealed vials: non-archived, non-failed, unexpired lots (pending QC + approved)
    usable = usable_lot_filters(today)
    total_vials_subquery = (
        db.query(
            Lot.antibody_id,
            func.count(Vial.id).label("total_vial_count"),
        )
        .join(Vial, Lot.id == Vial.lot_id)
        .filter(
            Lot.lab_id == lab_id,
            *usable,
            Vial.status == VialStatus.SEALED,
        )
        .group_by(Lot.antibody_id)
        .subquery()
    )

    # Approved lots' usable sealed vials only
    approved_vials_subquery = (
        db.query(
            Lot.antibody_id,
            func.count(Vial.id).label("approved_vial_count"),
        )
        .join(Vial, Lot.id == Vial.lot_id)
        .filter(
            Lot.lab_id == lab_id,
            *usable,
            Lot.qc_status == QCStatus.APPROVED,
            Vial.status == VialStatus.SEALED,
        )
        .group_by(Lot.antibody_id)
        .subquery()
    )

    # Antibodies below EITHER threshold
    antibodies = (
        db.query(Antibody)
        .outerjoin(
            total_vials_subquery,
            Antibody.id == total_vials_subquery.c.antibody_id,
        )
        .outerjoin(
            approved_vials_subquery,
            Antibody.id == approved_vials_subquery.c.antibody_id,
        )
        .filter(
            Antibody.lab_id == lab_id,
            Antibody.is_active.is_(True),
            or_(
                (Antibody.low_stock_threshold.isnot(None))
                & (
                    func.coalesce(total_vials_subquery.c.total_vial_count, 0)
                    < Antibody.low_stock_threshold
                ),
                (Antibody.approved_low_threshold.isnot(None))
                & (
                    func.coalesce(approved_vials_subquery.c.approved_vial_count, 0)
                    < Antibody.approved_low_threshold
                ),
            ),
        )
        .all()
    )

    return antibodies


def sealed_stock(db: Session, ab: Antibody) -> int:
    """Usable sealed vials of an antibody (see ``usable_lot_filters``).

    This is the count the dashboard's red "Reorder" badge compares with the
    reorder point (low_stock_threshold), so a request is flagged exactly
    when that badge would appear.
    """
    return (
        db.query(func.count(Vial.id))
        .join(Lot, Lot.id == Vial.lot_id)
        .filter(
            Lot.lab_id == ab.lab_id,
            Lot.antibody_id == ab.id,
            *usable_lot_filters(date.today()),
            Vial.status == VialStatus.SEALED,
        )
        .scalar()
    )


def sealed_stock_by_antibody(db: Session, lab_id: UUID, today: date) -> dict[UUID, int]:
    """Usable sealed vials per antibody in a lab, in one query.

    Same rule as ``sealed_stock``, for screens and jobs that check every
    reagent in a lab: asking per reagent cost one query each, which for a
    lab with a few hundred reagents meant hundreds of queries per page.
    Antibodies with no usable sealed vials are absent; read with ``.get(id, 0)``.
    """
    rows = (
        db.query(Lot.antibody_id, func.count(Vial.id))
        .join(Vial, Lot.id == Vial.lot_id)
        .filter(Lot.lab_id == lab_id, *usable_lot_filters(today), Vial.status == VialStatus.SEALED)
        .group_by(Lot.antibody_id)
        .all()
    )
    return dict(rows)


def flag_low_stock(db: Session, user: User, antibody_ids, source: str | None = None) -> list[OrderEmail]:
    """Add an order request for each antibody whose sealed stock fell below its reorder point.

    Nothing goes to a vendor: the request shows on the Orders page as
    "Requested", the same as one a tech made, and approvers get an email.

    Called after an action that can lower stock (opening vials, depleting a
    whole lot, archiving a lot, failing its QC) has committed. Skipped for
    labs that turned "flag_low_stock" off. Demo labs get the request too, so
    a visitor sees the same Orders page a real lab would, but no email. An antibody that
    already has an open order is left alone, so repeated drops never stack
    up requests. The antibody row is locked first, so two vials opened at the
    same moment can't both see "no open order" and each create one.

    The request asks for ``antibody_reorder_quantity``: the Order Quantity,
    else enough to fill up to the max stock, else the reorder point.
    Approvers can edit it before approving. It follows the
    lab's approval setting like any other request, is recorded in the audit
    log as reagent_order.flagged_low_stock under the user whose action triggered
    it (``source`` is added to the note when something other than that user's
    action did), and commits. Returns the emails for approvers, for the caller to send
    after the response.

    The user's own action has already been saved by then, so a failure here
    (a lock timeout, say) must not turn it into an error: it is logged, the
    flag work is rolled back, and no emails are returned.
    """
    try:
        return _flag_low_stock(db, user, antibody_ids, source)
    except Exception:
        db.rollback()
        logger.exception("Low stock flagging failed for lab %s", user.lab_id)
        return []


def _flag_low_stock(db: Session, user: User, antibody_ids, source: str | None) -> list[OrderEmail]:
    """Do the work of ``flag_low_stock``; the public wrapper catches failures so they never
    undo the user's own action.
    """
    ids = set(antibody_ids)
    if not ids:
        return []
    lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
    if not lab or not (lab.settings or {}).get("flag_low_stock", True):
        return []
    approval_required = (lab.settings or {}).get("order_approval_required", True)

    created: list[tuple[ReagentOrder, Antibody, int]] = []
    for ab_id in sorted(ids, key=str):
        ab = (
            db.query(Antibody)
            .filter(Antibody.id == ab_id, Antibody.lab_id == lab.id)
            .with_for_update()
            .first()
        )
        if not ab or not ab.is_active or ab.low_stock_threshold is None:
            continue
        in_stock = sealed_stock(db, ab)
        if in_stock >= ab.low_stock_threshold:
            continue
        has_open_order = (
            db.query(ReagentOrder.id)
            .filter(
                ReagentOrder.lab_id == lab.id,
                ReagentOrder.antibody_id == ab.id,
                ReagentOrder.status.in_(OPEN_STATUSES),
            )
            .first()
        )
        if has_open_order:
            continue

        order = ReagentOrder(
            lab_id=lab.id,
            antibody_id=ab.id,
            vendor=ab.vendor,
            catalog_number=ab.catalog_number,
            quantity=antibody_reorder_quantity(ab, in_stock),
            unit_price=last_unit_price(db, lab.id, antibody_id=ab.id),
            notes=f"Low stock: flagged by LabAid when sealed vials fell to {in_stock} (reorder at {ab.low_stock_threshold})",
            status=ReagentOrderStatus.REQUESTED,
            requested_by=user.id,
        )
        db.add(order)
        db.flush()
        _audit(
            db, user, order, "reagent_order.flagged_low_stock", None,
            f"Flagged for ordering: {in_stock} sealed left, reorder at {ab.low_stock_threshold}"
            + (f" ({source})" if source else ""),
        )
        if not approval_required:
            _approve(db, user, order, note="Auto-approved")
        created.append((order, ab, in_stock))
    db.commit()

    # Demo labs are used by anonymous visitors; they never email anyone.
    if not created or lab.is_demo:
        return []
    approvers = (
        db.query(User)
        .filter(User.lab_id == lab.id, User.is_active.is_(True), User.role.in_((UserRole.LAB_ADMIN, UserRole.SUPERVISOR)))
        .all()
    )
    return [
        order_low_stock_email(
            u.email, antibody_label(ab), order.quantity, in_stock, ab.low_stock_threshold,
            needs_approval=order.status == ReagentOrderStatus.REQUESTED,
        )
        for order, ab, in_stock in created
        for u in approvers
    ]


def trial_has_ended(lab: Lab, now: datetime) -> bool:
    """Whether the lab is on a trial that has run out, which leaves it read-only."""
    trial_end = lab.trial_ends_at
    if trial_end and trial_end.tzinfo is None:
        trial_end = trial_end.replace(tzinfo=timezone.utc)  # SQLite drops the timezone
    return lab.billing_status == "trial" and bool(trial_end) and trial_end < now


def flag_low_supplies(db: Session, user: User, supply_ids, source: str | None = None) -> list[OrderEmail]:
    """Add an order request for each supply whose usable stock fell below its reorder level.

    The supply counterpart of ``flag_low_stock``, with the same rules: the
    lab's "flag_low_stock" setting, no request while one is already open,
    the lab's approval setting, no email from demo labs, and a failure here
    never undoes the user's own (already saved) action. The request asks for
    ``supply_reorder_quantity`` packs.
    """
    try:
        return _flag_low_supplies(db, user, supply_ids, source)
    except Exception:
        db.rollback()
        logger.exception("Low supply flagging failed for lab %s", user.lab_id)
        return []


def _flag_low_supplies(db: Session, user: User, supply_ids, source: str | None) -> list[OrderEmail]:
    """Do the work of ``flag_low_supplies``; the public wrapper catches failures so they
    never undo the user's own action.
    """
    ids = set(supply_ids)
    if not ids:
        return []
    lab = db.query(Lab).filter(Lab.id == user.lab_id).first()
    # A lab that switched supplies off gets no supply requests, including from the hourly check.
    if not lab or not (lab.settings or {}).get("flag_low_stock", True) or not supply_service.supplies_enabled(lab):
        return []
    approval_required = (lab.settings or {}).get("order_approval_required", True)

    created: list[tuple[ReagentOrder, Supply, int]] = []
    for supply_id in sorted(ids, key=str):
        supply = (
            db.query(Supply)
            .filter(Supply.id == supply_id, Supply.lab_id == lab.id)
            .with_for_update(of=Supply)
            .populate_existing()
            .first()
        )
        if not supply or not supply.is_active or supply.low_stock_threshold is None:
            continue
        in_stock = supply_service.on_hand(supply)
        if in_stock >= supply.low_stock_threshold:
            continue
        has_open_order = (
            db.query(ReagentOrder.id)
            .filter(
                ReagentOrder.lab_id == lab.id,
                ReagentOrder.supply_id == supply.id,
                ReagentOrder.status.in_(OPEN_STATUSES),
            )
            .first()
        )
        if has_open_order:
            continue

        pack = pack_size(supply)
        quantity = supply_reorder_quantity(supply, in_stock)
        unit = supply_service.pluralize(supply.unit_name, in_stock)
        order = ReagentOrder(
            lab_id=lab.id,
            supply_id=supply.id,
            units_per_package=pack,
            vendor=supply.vendor,
            catalog_number=supply.catalog_number,
            quantity=quantity,
            unit_price=last_unit_price(db, lab.id, supply_id=supply.id),
            notes=f"Low stock: flagged by LabAid when stock fell to {in_stock} {unit} (reorder at {supply.low_stock_threshold})",
            status=ReagentOrderStatus.REQUESTED,
            requested_by=user.id,
        )
        db.add(order)
        db.flush()
        _audit(
            db, user, order, "reagent_order.flagged_low_stock", None,
            f"Flagged for ordering: {in_stock} {unit} left, reorder at {supply.low_stock_threshold}"
            + (f" ({source})" if source else ""),
        )
        if not approval_required:
            _approve(db, user, order, note="Auto-approved")
        created.append((order, supply, in_stock))
    db.commit()

    if not created or lab.is_demo:
        return []
    approvers = (
        db.query(User)
        .filter(User.lab_id == lab.id, User.is_active.is_(True), User.role.in_((UserRole.LAB_ADMIN, UserRole.SUPERVISOR)))
        .all()
    )
    return [
        order_low_stock_email(
            u.email, supply.name, order.quantity, in_stock, supply.low_stock_threshold,
            needs_approval=order.status == ReagentOrderStatus.REQUESTED,
            unit=supply.unit_name,
            order_unit=supply.package_name if order.units_per_package else supply.unit_name,
        )
        for order, supply, in_stock in created
        for u in approvers
    ]


def flag_low_stock_all_labs(db: Session) -> list[OrderEmail]:
    """Run the reorder flag for antibodies and supplies whose stock just dropped through expiry.

    Stock also drops without anyone acting: a lot passing its expiration
    date stops counting overnight. The scheduled job calls this so those
    drops still create order requests. Only antibodies with a lot that
    expired in the last two days are checked (two, so one missed run is
    caught), and an antibody with any order created since the start of
    yesterday is skipped. Without those limits a request a supervisor
    rejected, or an antibody deliberately left low, would be re-requested
    and re-emailed every hour. Expiry-tracked supplies get the same check
    for a lot (batch with stock) that expired in the last two days.

    Each request is recorded under the lab's longest-serving active admin,
    marked as coming from the scheduled check. Suspended labs, labs whose
    trial has ended (both read-only) and labs with no active admin are
    skipped. That includes a demo lab nobody is using, whose demo user is
    inactive. Returns the approver emails for the caller to send.
    """
    emails: list[OrderEmail] = []
    now = datetime.now(timezone.utc)
    today = date.today()
    recent_orders_since = datetime.combine(today - timedelta(days=1), time.min, tzinfo=timezone.utc)
    labs = db.query(Lab).filter(Lab.is_active.is_(True), Lab.deleted_at.is_(None)).all()
    for lab in labs:
        if trial_has_ended(lab, now):
            continue
        admin = (
            db.query(User)
            .filter(User.lab_id == lab.id, User.is_active.is_(True), User.role == UserRole.LAB_ADMIN)
            .order_by(User.created_at, User.id)
            .first()
        )
        if not admin:
            continue
        recently_ordered = select(ReagentOrder.antibody_id).where(
            ReagentOrder.lab_id == lab.id,
            ReagentOrder.antibody_id.isnot(None),
            ReagentOrder.created_at >= recent_orders_since,
        )
        antibody_ids = [
            ab_id for (ab_id,) in db.query(Antibody.id).distinct().join(Lot, Lot.antibody_id == Antibody.id).filter(
                Antibody.lab_id == lab.id,
                Antibody.is_active.is_(True),
                Antibody.low_stock_threshold.isnot(None),
                Lot.lab_id == lab.id,
                Lot.expiration_date >= today - timedelta(days=2),
                Lot.expiration_date < today,
                Antibody.id.not_in(recently_ordered),
            )
        ]
        emails += flag_low_stock(db, admin, antibody_ids, source="scheduled stock check")

        recently_ordered_supplies = select(ReagentOrder.supply_id).where(
            ReagentOrder.lab_id == lab.id,
            ReagentOrder.supply_id.isnot(None),
            ReagentOrder.created_at >= recent_orders_since,
        )
        supply_ids = [
            sid for (sid,) in db.query(Supply.id).distinct().join(SupplyBatch, SupplyBatch.supply_id == Supply.id).filter(
                Supply.lab_id == lab.id,
                Supply.is_active.is_(True),
                Supply.low_stock_threshold.isnot(None),
                SupplyBatch.lab_id == lab.id,
                SupplyBatch.quantity > 0,
                SupplyBatch.expiration_date >= today - timedelta(days=2),
                SupplyBatch.expiration_date < today,
                Supply.id.not_in(recently_ordered_supplies),
            )
        ]
        emails += flag_low_supplies(db, admin, supply_ids, source="scheduled stock check")
    return emails


def _order_rows(db: Session, orders: list[ReagentOrder]) -> list[dict]:
    """Flatten orders into export rows (CSV and PDF reports), with line totals and the days
    from ordered to received.
    """
    enriched = enrich_orders(db, orders)
    rows = []
    for o in enriched:
        lead_days = None
        if o.ordered_at and o.received_at:
            lead_days = (o.received_at.date() - o.ordered_at.date()).days
        line_total = o.unit_price * o.quantity if o.unit_price is not None else None
        rows.append({
            "item": o.antibody_label or o.supply_label or o.item_name or "",
            "vendor": o.vendor or "",
            "catalog_number": o.catalog_number or "",
            "quantity": o.quantity,
            "quantity_received": o.quantity_received,
            "unit_price": f"{o.unit_price:.2f}" if o.unit_price is not None else "",
            "line_total": f"{line_total:.2f}" if line_total is not None else "",
            "cost_center": o.cost_center or "",
            "status": o.status.value,
            "requested_by": o.requested_by_name or "",
            "requested": o.created_at.date().isoformat() if o.created_at else "",
            "ordered": o.ordered_at.date().isoformat() if o.ordered_at else "",
            "po_number": o.po_number or "",
            "received": o.received_at.date().isoformat() if o.received_at else "",
            "lead_days": "" if lead_days is None else str(lead_days),
            "notes": o.notes or "",
            "ordered_by": o.ordered_by_name or "",
            "vendor_order_number": o.vendor_order_number or "",
            "expected": o.expected_date.isoformat() if o.expected_date else "",
            "lots": ", ".join(sorted({r.lot_number for r in o.receipts if r.lot_number})),
            "documents": o.document_count,
        })
    return rows


def purchasing_list(db: Session, lab_id: UUID) -> list[dict]:
    """Approved orders not yet placed, grouped by vendor for whoever does purchasing."""
    orders = (
        db.query(ReagentOrder)
        .options(selectinload(ReagentOrder.receipts))
        .filter(ReagentOrder.lab_id == lab_id, ReagentOrder.status == ReagentOrderStatus.APPROVED)
        .all()
    )
    rows = _order_rows(db, orders)
    return sorted(rows, key=lambda r: (r["vendor"].lower(), r["catalog_number"], r["item"].lower()))


def order_history(db: Session, lab_id: UUID, date_from: date | None, date_to: date | None) -> list[dict]:
    """Every order in the lab, newest first, optionally limited to those created in a date range.

    Both bounds are inclusive whole UTC days, so date_to includes orders
    created at any time on that day.
    """
    q = (
        db.query(ReagentOrder)
        .options(selectinload(ReagentOrder.receipts))
        .filter(ReagentOrder.lab_id == lab_id)
    )
    if date_from:
        q = q.filter(ReagentOrder.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        q = q.filter(ReagentOrder.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    return _order_rows(db, q.order_by(ReagentOrder.created_at.desc()).all())


def orders_report(
    db: Session,
    lab_id: UUID,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    antibody_id: UUID | None = None,
    vendor: str | None = None,
    status: str | None = None,
) -> list[dict]:
    """Orders for the Reports tab, newest first, filtered by request date, antibody, vendor and status.

    Dates are whole UTC days; ``date_to`` is exclusive, matching the
    Reports tab's month picker, which sends the first day of the month after
    the last one chosen. ``vendor`` matches
    ignoring case. ``status`` is a ReagentOrderStatus value, or "open" for
    every order not yet finished. An unknown status is refused.
    """
    q = (
        db.query(ReagentOrder)
        .options(selectinload(ReagentOrder.receipts))
        .filter(ReagentOrder.lab_id == lab_id)
    )
    if date_from:
        q = q.filter(ReagentOrder.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        q = q.filter(ReagentOrder.created_at < datetime.combine(date_to, time.min, tzinfo=timezone.utc))
    if antibody_id:
        q = q.filter(ReagentOrder.antibody_id == antibody_id)
    if vendor and vendor.strip():
        q = q.filter(func.lower(ReagentOrder.vendor) == vendor.strip().lower())
    if status == "open":
        q = q.filter(ReagentOrder.status.in_(OPEN_STATUSES))
    elif status:
        try:
            q = q.filter(ReagentOrder.status == ReagentOrderStatus(status))
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Unknown status: {status}")
    return _order_rows(db, q.order_by(ReagentOrder.created_at.desc()).all())
