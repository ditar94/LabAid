"""One view across the labs a manager runs, for people with seats in several labs.

A lab network's operations or purchasing lead wants to see, without
switching labs, which site is short, which is sitting on stock that will
expire, what's waiting for QC and what each site has spent this month. The
overview covers only labs where the person holds an active seat as a lab
admin or supervisor, so it never reaches a lab they couldn't open anyway.
"""

from datetime import date
from uuid import UUID

from sqlalchemy.orm import Session, selectinload

from app.models.models import Antibody, Lab, Lot, QCStatus, ReagentOrder, Supply, User, UserRole
from app.services import lab_seat_service, spend_report_service, supply_service
from app.services.alert_digest_service import expiring_lots_query
from app.services.order_service import OPEN_STATUSES, low_stock_antibodies, sealed_stock_by_antibody
from app.services.stock_levels import is_overstocked

MANAGER_ROLES = (UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def managed_labs(db: Session, user: User) -> list[tuple[User, Lab]]:
    """The person's seats where they are a lab admin or supervisor, by lab name."""
    return [(seat, lab) for seat, lab in lab_seat_service.list_seats(db, user) if seat.role in MANAGER_ROLES]


def _supply_counts(db: Session, lab: Lab, today: date) -> tuple[int, int]:
    """(low, overstocked) active supplies, or zeros when the lab has supplies off."""
    if not supply_service.supplies_enabled(lab):
        return 0, 0
    low = over = 0
    supplies = (
        db.query(Supply)
        .filter(Supply.lab_id == lab.id, Supply.is_active.is_(True))
        .options(selectinload(Supply.batches))
    )
    for supply in supplies:
        in_stock = supply_service.on_hand(supply, today)
        if supply.low_stock_threshold is not None and in_stock < supply.low_stock_threshold:
            low += 1
        if is_overstocked(in_stock, supply.max_stock):
            over += 1
    return low, over


def _overstocked_reagents(db: Session, lab_id: UUID, today: date) -> int:
    """Active reagents holding more usable sealed vials than their max stock."""
    reagents = db.query(Antibody).filter(
        Antibody.lab_id == lab_id, Antibody.is_active.is_(True), Antibody.max_stock.isnot(None)
    )
    in_stock = sealed_stock_by_antibody(db, lab_id, today)
    return sum(1 for ab in reagents if is_overstocked(in_stock.get(ab.id, 0), ab.max_stock))


def lab_summary(db: Session, lab: Lab, today: date, month_start: date, tz: str | None) -> dict:
    """The numbers a manager compares across sites, for one lab.

    Each uses the same rule as that lab's own dashboard and alert emails, so
    the overview never disagrees with what the site sees.
    """
    low_supplies, over_supplies = _supply_counts(db, lab, today)
    spend = spend_report_service.spend_summary(
        spend_report_service.spend_lines(db, [lab.id], date_from=month_start, tz=tz)
    )
    return {
        "low_stock_reagents": len(low_stock_antibodies(db, lab.id, today)),
        "low_stock_supplies": low_supplies,
        "overstocked": _overstocked_reagents(db, lab.id, today) + over_supplies,
        "expiring_lots": expiring_lots_query(db, lab, today).count(),
        "pending_qc": db.query(Lot).filter(
            Lot.lab_id == lab.id, Lot.qc_status == QCStatus.PENDING, Lot.is_archived.is_(False)
        ).count(),
        "open_orders": db.query(ReagentOrder).filter(
            ReagentOrder.lab_id == lab.id, ReagentOrder.status.in_(OPEN_STATUSES)
        ).count(),
        "spend_this_month": spend["total"],
        "unpriced_orders_this_month": spend["unpriced"],
    }


def organization_overview(db: Session, user: User, today: date, tz: str | None) -> list[dict]:
    """One row per lab the person manages, with that lab's summary."""
    month_start = today.replace(day=1)
    return [
        {
            "lab_id": lab.id,
            "lab_name": lab.name,
            "role": seat.role,
            "is_current": seat.id == user.id,
            **lab_summary(db, lab, today, month_start, tz),
        }
        for seat, lab in managed_labs(db, user)
    ]
