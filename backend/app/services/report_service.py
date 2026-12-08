"""Report data-fetching service for compliance exports.

Each function returns structured dicts ready for rendering into CSV or PDF.
All queries are lab-scoped and read-only.
"""

import calendar
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session

from app.models.models import (
    Antibody,
    AuditLog,
    CocktailLot,
    CocktailLotSource,
    CocktailRecipe,
    CocktailRecipeComponent,
    Lot,
    LotDocument,
    QCStatus,
    StorageCell,
    StorageUnit,
    User,
    Vial,
    VialStatus,
)
from app.services.audit import batch_resolve_audit_logs
from app.services.labels import antibody_label


MAX_AUDIT_ROWS = 50_000


def _resolve_user_map(db: Session, user_ids: set[UUID]) -> dict[UUID, str]:
    """Map user ids to full names in one query, for the "received by" and "approved by" columns."""
    if not user_ids:
        return {}
    rows = db.query(User.id, User.full_name).filter(User.id.in_(user_ids)).all()
    return {r.id: r.full_name for r in rows}


def _make_date_inclusive(date_to: date | None) -> date | None:
    """Add 1 day to make the upper bound inclusive (< next day)."""
    if date_to:
        return date_to + timedelta(days=1)
    return None


def _fmt_date(dt: datetime | date | None) -> str:
    """Format a date or timestamp as YYYY-MM-DD for report cells; missing dates are blank."""
    if dt is None:
        return ""
    if isinstance(dt, datetime):
        return dt.strftime("%Y-%m-%d")
    return str(dt)


# ── Lot Activity Report ───────────────────────────────────────────────────


def _antibody_name_map(db: Session, antibody_ids: set[UUID]) -> dict[UUID, str]:
    """Short name: the kit name, or 'Target-Fluorochrome'."""
    if not antibody_ids:
        return {}
    rows = db.query(Antibody.id, Antibody.name, Antibody.target, Antibody.fluorochrome).filter(
        Antibody.id.in_(antibody_ids)
    ).all()
    return {r.id: antibody_label(r) for r in rows}


def _antibody_full_map(db: Session, antibody_ids: set[UUID]) -> dict[UUID, str]:
    """Full label: the short name, then ' - Vendor'."""
    if not antibody_ids:
        return {}
    rows = db.query(Antibody.id, Antibody.name, Antibody.target, Antibody.fluorochrome, Antibody.vendor).filter(
        Antibody.id.in_(antibody_ids)
    ).all()
    result = {}
    for r in rows:
        name = antibody_label(r)
        if r.vendor:
            name += f" - {r.vendor}"
        result[r.id] = name
    return result


def get_lot_activity_data(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """One row per lot: received, QC, opened milestones + vial counts."""
    lots_q = db.query(Lot).filter(Lot.lab_id == lab_id)
    if antibody_id:
        lots_q = lots_q.filter(Lot.antibody_id == antibody_id)
    if lot_id:
        lots_q = lots_q.filter(Lot.id == lot_id)
    if date_from:
        lots_q = lots_q.filter(Lot.created_at >= date_from)
    if date_to:
        lots_q = lots_q.filter(Lot.created_at < _make_date_inclusive(date_to))
    lots = lots_q.order_by(Lot.created_at.desc()).all()
    if not lots:
        return []

    lot_ids = [l.id for l in lots]

    # Batch: vials for all lots
    vials = db.query(Vial).filter(Vial.lot_id.in_(lot_ids)).all()
    vials_by_lot: dict[UUID, list[Vial]] = {}
    for v in vials:
        vials_by_lot.setdefault(v.lot_id, []).append(v)

    # Batch: QC docs exist per lot
    qc_doc_lot_ids = set(
        r[0] for r in db.query(LotDocument.lot_id)
        .filter(
            LotDocument.lot_id.in_(lot_ids),
            LotDocument.is_qc_document.is_(True),
            LotDocument.is_deleted == False,  # noqa: E712
        )
        .distinct()
        .all()
    )

    # Batch: received-by user — from audit log vial.received action on each lot
    received_audit = (
        db.query(AuditLog.entity_id, AuditLog.user_id)
        .filter(
            AuditLog.entity_id.in_(lot_ids),
            AuditLog.action == "vial.received",
        )
        .order_by(AuditLog.created_at.asc())
        .all()
    )
    # First received event per lot
    received_by_lot: dict[UUID, UUID] = {}
    for entity_id, user_id in received_audit:
        if entity_id not in received_by_lot:
            received_by_lot[entity_id] = user_id

    # Batch: the note on each lot's latest QC decision (why it passed or failed)
    qc_audit = (
        db.query(AuditLog.entity_id, AuditLog.note)
        .filter(
            AuditLog.lab_id == lab_id,
            AuditLog.entity_id.in_(lot_ids),
            AuditLog.action.in_(("lot.qc_approved", "lot.qc_failed", "lot.qc_pending")),
        )
        .order_by(AuditLog.created_at.asc())
        .all()
    )
    qc_note_by_lot = {entity_id: note or "" for entity_id, note in qc_audit}

    # Batch: QC approved-by user
    approver_ids = {l.qc_approved_by for l in lots if l.qc_approved_by}
    all_user_ids = set(received_by_lot.values()) | approver_ids
    user_map = _resolve_user_map(db, all_user_ids)

    # Resolve antibody names (short for column, full for PDF headers)
    ab_ids = {l.antibody_id for l in lots}
    ab_map = _antibody_name_map(db, ab_ids)
    ab_full = _antibody_full_map(db, ab_ids)

    result = []
    for lot in lots:
        lot_vials = vials_by_lot.get(lot.id, [])
        opened_dates = [v.opened_at for v in lot_vials if v.opened_at]
        received_dates = [v.received_at for v in lot_vials if v.received_at]

        result.append({
            "antibody": ab_map.get(lot.antibody_id, ""),
            "antibody_full": ab_full.get(lot.antibody_id, ""),
            "lot_number": lot.lot_number,
            "expiration": _fmt_date(lot.expiration_date),
            "received": _fmt_date(min(received_dates)) if received_dates else "",
            "received_by": user_map.get(received_by_lot.get(lot.id), ""),
            "qc_doc": "Yes" if lot.id in qc_doc_lot_ids else "No",
            "qc_status": lot.qc_status.value.title(),
            "qc_note": qc_note_by_lot.get(lot.id, ""),
            "qc_approved": _fmt_date(lot.qc_approved_at),
            "qc_approved_by": user_map.get(lot.qc_approved_by, "") if lot.qc_approved_by else "",
            "first_opened": _fmt_date(min(opened_dates)) if opened_dates else "",
            "last_opened": _fmt_date(max(opened_dates)) if opened_dates else "",
        })

    return result


def get_lot_activity_range(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Min/max lot.created_at, optionally filtered by antibody."""
    q = db.query(sa_func.min(Lot.created_at), sa_func.max(Lot.created_at)).filter(
        Lot.lab_id == lab_id
    )
    if antibody_id:
        q = q.filter(Lot.antibody_id == antibody_id)
    row = q.one()
    return row[0], row[1]


def get_usage_range(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Min/max vial.opened_at for usage date range, optionally filtered by antibody."""
    q = db.query(sa_func.min(Vial.opened_at), sa_func.max(Vial.opened_at)).join(
        Lot, Vial.lot_id == Lot.id
    ).filter(Lot.lab_id == lab_id, Vial.opened_at.isnot(None))
    if antibody_id:
        q = q.filter(Lot.antibody_id == antibody_id)
    row = q.one()
    return row[0], row[1]


# ── Usage Report ──────────────────────────────────────────────────────────


def get_usage_data(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """Consumption analytics: one row per lot with rate and status."""
    lots_q = db.query(Lot).filter(Lot.lab_id == lab_id)
    if antibody_id:
        lots_q = lots_q.filter(Lot.antibody_id == antibody_id)
    if lot_id:
        lots_q = lots_q.filter(Lot.id == lot_id)

    # Usage report filters by vial opened_at (usage dates), not lot received date.
    # Include a lot if any of its vials were opened within the range.
    if date_from:
        lots_q = lots_q.filter(Lot.id.in_(
            db.query(Vial.lot_id).filter(Vial.opened_at >= date_from).distinct()
        ))
    if date_to:
        lots_q = lots_q.filter(Lot.id.in_(
            db.query(Vial.lot_id).filter(
                Vial.opened_at < _make_date_inclusive(date_to)
            ).distinct()
        ))

    lots = lots_q.order_by(Lot.created_at.desc()).all()
    if not lots:
        return []

    lot_ids = [l.id for l in lots]
    vials = db.query(Vial).filter(Vial.lot_id.in_(lot_ids)).all()
    vials_by_lot: dict[UUID, list[Vial]] = {}
    for v in vials:
        vials_by_lot.setdefault(v.lot_id, []).append(v)

    # Resolve antibody names
    ab_ids = {l.antibody_id for l in lots}
    ab_map = _antibody_name_map(db, ab_ids)
    ab_full = _antibody_full_map(db, ab_ids)

    now = datetime.now(timezone.utc)
    result = []
    for lot in lots:
        lot_vials = vials_by_lot.get(lot.id, [])
        total = len(lot_vials)
        consumed = sum(1 for v in lot_vials if v.status in (VialStatus.OPENED, VialStatus.DEPLETED))
        opened_dates = [v.opened_at for v in lot_vials if v.opened_at]
        depleted_dates = [v.depleted_at for v in lot_vials if v.depleted_at]
        received_dates = [v.received_at for v in lot_vials if v.received_at]

        first_opened = min(opened_dates) if opened_dates else None
        last_opened = max(opened_dates) if opened_dates else None

        # Avg consumption per week
        avg_week = ""
        if first_opened and consumed > 0:
            end_point = max(depleted_dates) if depleted_dates else now
            weeks = max(1, (end_point - first_opened).days / 7)
            avg_week = f"{consumed / weeks:.1f}"

        # Status
        sealed = sum(1 for v in lot_vials if v.status == VialStatus.SEALED)
        opened_count = sum(1 for v in lot_vials if v.status == VialStatus.OPENED)
        if lot.is_archived:
            status = "Archived"
        elif sealed == 0 and opened_count == 0 and total > 0:
            status = "Depleted"
        elif total == 0:
            status = "Empty"
        else:
            status = "Active"

        result.append({
            "antibody": ab_map.get(lot.antibody_id, ""),
            "antibody_full": ab_full.get(lot.antibody_id, ""),
            "lot_number": lot.lot_number,
            "lot_id": str(lot.id),
            "expiration_raw": lot.expiration_date,
            "is_archived": lot.is_archived,
            "sealed_count": sealed,
            "_first_opened_dt": first_opened,
            "_last_opened_dt": last_opened,
            "expiration": _fmt_date(lot.expiration_date),
            "received": _fmt_date(min(received_dates)) if received_dates else "",
            "vials_received": total,
            "vials_consumed": consumed,
            "first_opened": _fmt_date(first_opened),
            "last_opened": _fmt_date(last_opened),
            "avg_week": avg_week,
            "status": status,
        })

    # FEFO Current/New badges per antibody: among non-archived lots with
    # sealed vials, the one with the earliest expiration date is "Current",
    # rest are "New".  Group by antibody so cross-antibody lots don't clash.
    by_ab: dict[str, list[dict]] = {}
    for r in result:
        if not r["is_archived"] and r["sealed_count"] > 0:
            by_ab.setdefault(r["antibody"], []).append(r)

    def _exp_key(r: dict):
        return (r["expiration_raw"] is None, r["expiration_raw"] or "")

    for eligible in by_ab.values():
        if len(eligible) >= 2:
            eligible.sort(key=_exp_key)
            current_id = eligible[0]["lot_id"]
            for r in result:
                if r["lot_id"] == current_id:
                    r["status"] = "Current"
                elif r in eligible:
                    r["status"] = "New"

    # Antibody-level weighted average: total consumed / weeks between
    # earliest first_opened and latest last_opened across lots in this report
    ab_stats: dict[str, dict] = {}
    for r in result:
        ab = r["antibody"]
        if ab not in ab_stats:
            ab_stats[ab] = {"consumed": 0, "first_opened": None, "last_opened": None}
        ab_stats[ab]["consumed"] += r["vials_consumed"]
        fo = r["_first_opened_dt"]
        lo = r["_last_opened_dt"]
        if fo:
            cur = ab_stats[ab]["first_opened"]
            if cur is None or fo < cur:
                ab_stats[ab]["first_opened"] = fo
        if lo:
            cur = ab_stats[ab]["last_opened"]
            if cur is None or lo > cur:
                ab_stats[ab]["last_opened"] = lo

    ab_avg: dict[str, str] = {}
    for ab, stats in ab_stats.items():
        if stats["first_opened"] and stats["last_opened"] and stats["consumed"] > 0:
            weeks = max(1, (stats["last_opened"] - stats["first_opened"]).days / 7)
            ab_avg[ab] = f"{stats['consumed'] / weeks:.1f}"
        else:
            ab_avg[ab] = ""

    for r in result:
        r["ab_avg_week"] = ab_avg.get(r["antibody"], "")

    # Remove internal fields before returning
    for r in result:
        del r["lot_id"]
        del r["expiration_raw"]
        del r["is_archived"]
        del r["sealed_count"]
        del r["_first_opened_dt"]
        del r["_last_opened_dt"]

    return result


# ── Usage Trend (by Month) ────────────────────────────────────────────────


def get_usage_trend_data(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """Monthly consumption buckets: vials opened, lots active, avg/week.

    Returns one row per antibody per month. Months with zero usage are included
    so the trend has no gaps.
    """
    # Resolve the effective date range.
    # date_to is normalised to *exclusive* format (first day of the month
    # after the intended end), matching what MonthPicker sends.
    if not date_from or not date_to:
        mn, mx = get_usage_range(db, lab_id=lab_id, antibody_id=antibody_id)
        if not mn or not mx:
            return []
        if not date_from:
            date_from = mn.date().replace(day=1)
        if not date_to:
            # Set to first of the month after max date (exclusive format)
            y, m = mx.date().year, mx.date().month
            date_to = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)

    # date_to is already exclusive — use directly for SQL filtering
    # Query vials with opened_at in range, joined to lots for filtering
    vials_q = (
        db.query(
            Vial.opened_at,
            Vial.lot_id,
            Lot.antibody_id,
        )
        .join(Lot, Vial.lot_id == Lot.id)
        .filter(
            Lot.lab_id == lab_id,
            Vial.opened_at.isnot(None),
            Vial.opened_at >= date_from,
        )
    )
    if date_to:
        vials_q = vials_q.filter(Vial.opened_at < date_to)
    if antibody_id:
        vials_q = vials_q.filter(Lot.antibody_id == antibody_id)

    vial_rows = vials_q.all()

    # Resolve antibody names
    ab_ids = {r.antibody_id for r in vial_rows}
    if not ab_ids:
        # No data at all — if we have a date range, still return empty months
        if antibody_id:
            ab_ids = {antibody_id}
        else:
            return []

    ab_map = _antibody_name_map(db, ab_ids)
    ab_full = _antibody_full_map(db, ab_ids)

    # Bucket vials by (antibody_id, year, month)
    buckets: dict[tuple[UUID, int, int], dict] = {}
    for opened_at, lot_id, ab_id in vial_rows:
        key = (ab_id, opened_at.year, opened_at.month)
        if key not in buckets:
            buckets[key] = {"vials": 0, "lots": set()}
        buckets[key]["vials"] += 1
        buckets[key]["lots"].add(lot_id)

    # Generate all months in the range for each antibody (include zero months).
    # iter_end is the last *inclusive* day — subtract 1 from exclusive date_to.
    iter_end = date_to - timedelta(days=1)

    def _iter_months(start: date, end: date):
        y, m = start.year, start.month
        while (y, m) <= (end.year, end.month):
            yield y, m
            m += 1
            if m > 12:
                m = 1
                y += 1

    month_names = [
        "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ]

    result = []
    for ab_id in sorted(ab_ids, key=lambda a: ab_map.get(a, "")):
        ab_total_vials = 0
        ab_rows = []

        for year, month in _iter_months(date_from, iter_end):
            key = (ab_id, year, month)
            vials_opened = buckets.get(key, {}).get("vials", 0)
            lots_active = len(buckets.get(key, {}).get("lots", set()))
            days = calendar.monthrange(year, month)[1]
            weeks = days / 7
            avg_week = f"{vials_opened / weeks:.1f}" if vials_opened > 0 else "0.0"

            ab_total_vials += vials_opened
            ab_rows.append({
                "antibody": ab_map.get(ab_id, ""),
                "antibody_full": ab_full.get(ab_id, ""),
                "month": f"{year}-{month:02d}",
                "month_label": f"{month_names[month]} {year}",
                "vials_opened": vials_opened,
                "lots_active": lots_active,
                "weeks": f"{weeks:.2f}",
                "avg_week": avg_week,
            })

        # Compute total row for this antibody
        total_days = (date_to - date_from).days  # date_to is exclusive
        total_weeks = max(1, total_days / 7)
        total_avg = f"{ab_total_vials / total_weeks:.1f}" if ab_total_vials > 0 else "0.0"

        for r in ab_rows:
            r["total_vials"] = ab_total_vials
            r["total_weeks"] = f"{total_weeks:.2f}"
            r["total_avg_week"] = total_avg

        result.extend(ab_rows)

    return result


# ── Admin Activity Report ─────────────────────────────────────────────────

ADMIN_ACTIONS = [
    "user.created",
    "user.role_changed",
    "user.updated",
    "user.password_reset",
    "user.password_changed",
    "user.password_set_via_invite",
    "lab.settings_updated",
    "lab.suspended",
    "lab.reactivated",
    "lab.billing_updated",
    "support.impersonate_start",
    "support.impersonate_end",
    "fluorochrome.updated",
    "fluorochrome.archived",
    "storage_unit.created",
    "storage_unit.deleted",
    "cocktail_recipe.created",
    "cocktail_recipe.updated",
    "ticket.status_changed",
]

ACTION_LABELS = {
    "user.created": "User Created",
    "user.role_changed": "Role Changed",
    "user.updated": "User Updated",
    "user.password_reset": "Password Reset",
    "user.password_changed": "Password Changed",
    "user.password_set_via_invite": "Invite Accepted",
    "lab.settings_updated": "Settings Updated",
    "lab.suspended": "Lab Suspended",
    "lab.reactivated": "Lab Reactivated",
    "lab.billing_updated": "Billing Updated",
    "support.impersonate_start": "Support Session Started",
    "support.impersonate_end": "Support Session Ended",
    "fluorochrome.updated": "Fluorochrome Updated",
    "fluorochrome.archived": "Fluorochrome Archived",
    "storage_unit.created": "Storage Unit Created",
    "storage_unit.deleted": "Storage Unit Deleted",
    "cocktail_recipe.created": "Cocktail Recipe Created",
    "cocktail_recipe.updated": "Cocktail Recipe Updated",
    "ticket.status_changed": "Support Ticket Status Changed",
}


def get_admin_activity_data(
    db: Session,
    *,
    lab_id: UUID,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """Admin/settings audit events with human-readable labels."""
    q = db.query(AuditLog).filter(
        AuditLog.lab_id == lab_id,
        AuditLog.action.in_(ADMIN_ACTIONS),
    )
    if date_from:
        q = q.filter(AuditLog.created_at >= date_from)
    if date_to:
        q = q.filter(AuditLog.created_at < _make_date_inclusive(date_to))

    logs = q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(MAX_AUDIT_ROWS).all()
    if not logs:
        return []

    user_map = _resolve_user_map(db, {log.user_id for log in logs})
    labels_map, _ = batch_resolve_audit_logs(db, logs)

    return [
        {
            "timestamp": log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else "",
            "action": ACTION_LABELS.get(log.action, log.action),
            "performed_by": user_map.get(log.user_id, str(log.user_id)),
            "target": labels_map.get(log.entity_id, str(log.entity_id)),
            "details": log.note or "",
        }
        for log in logs
    ]


def get_admin_activity_range(
    db: Session,
    *,
    lab_id: UUID,
) -> tuple[datetime | None, datetime | None]:
    """Earliest and latest admin activity in the lab's audit log, so the Reports tab can
    offer a date range that has data.
    """
    row = (
        db.query(sa_func.min(AuditLog.created_at), sa_func.max(AuditLog.created_at))
        .filter(AuditLog.lab_id == lab_id, AuditLog.action.in_(ADMIN_ACTIONS))
        .one()
    )
    return row[0], row[1]


# ── Audit Trail Export ────────────────────────────────────────────────────


def get_audit_trail_data(
    db: Session,
    *,
    lab_id: UUID,
    date_from: date | None = None,
    date_to: date | None = None,
    entity_type: str | None = None,
    action: str | None = None,
) -> list[dict]:
    """Fetch resolved audit trail rows for a lab."""
    q = db.query(AuditLog).filter(AuditLog.lab_id == lab_id)

    if date_from:
        q = q.filter(AuditLog.created_at >= date_from)
    if date_to:
        q = q.filter(AuditLog.created_at < _make_date_inclusive(date_to))
    if entity_type:
        q = q.filter(AuditLog.entity_type == entity_type)
    if action:
        actions = [a.strip() for a in action.split(",") if a.strip()]
        if len(actions) == 1:
            q = q.filter(AuditLog.action == actions[0])
        else:
            q = q.filter(AuditLog.action.in_(actions))

    logs = q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(MAX_AUDIT_ROWS).all()
    if not logs:
        return []

    user_map = _resolve_user_map(db, {log.user_id for log in logs})
    labels_map, _ = batch_resolve_audit_logs(db, logs)

    return [
        {
            "timestamp": log.created_at.strftime("%Y-%m-%d %H:%M:%S") if log.created_at else "",
            "user": user_map.get(log.user_id, str(log.user_id)),
            "action": log.action,
            "entity_type": log.entity_type,
            "entity": labels_map.get(log.entity_id, str(log.entity_id)),
            "note": log.note or "",
            "support": "Yes" if log.is_support_action else "No",
        }
        for log in logs
    ]


# ── Cocktail Lot Report ─────────────────────────────────────────────────


def get_cocktail_lot_data(
    db: Session,
    *,
    lab_id: UUID,
    recipe_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict]:
    """One row per cocktail lot: recipe, dates, QC, renewal, status, components."""
    q = db.query(CocktailLot).filter(CocktailLot.lab_id == lab_id)
    if recipe_id:
        q = q.filter(CocktailLot.recipe_id == recipe_id)
    if lot_id:
        q = q.filter(CocktailLot.id == lot_id)
    if date_from:
        q = q.filter(CocktailLot.preparation_date >= date_from)
    if date_to:
        q = q.filter(CocktailLot.preparation_date < _make_date_inclusive(date_to))
    lots = q.order_by(CocktailLot.preparation_date.desc()).all()
    if not lots:
        return []

    lot_ids = [cl.id for cl in lots]
    recipe_ids = list({cl.recipe_id for cl in lots})

    # Batch: recipes
    recipes = db.query(CocktailRecipe).filter(CocktailRecipe.id.in_(recipe_ids)).all()
    recipe_map = {r.id: r for r in recipes}

    # Batch: components per recipe
    components = (
        db.query(CocktailRecipeComponent)
        .filter(CocktailRecipeComponent.recipe_id.in_(recipe_ids))
        .order_by(CocktailRecipeComponent.ordinal)
        .all()
    )
    comps_by_recipe: dict[UUID, list] = {}
    for c in components:
        comps_by_recipe.setdefault(c.recipe_id, []).append(c)

    # Batch: sources
    sources = db.query(CocktailLotSource).filter(CocktailLotSource.cocktail_lot_id.in_(lot_ids)).all()
    sources_by_lot: dict[UUID, list] = {}
    for s in sources:
        sources_by_lot.setdefault(s.cocktail_lot_id, []).append(s)

    # Batch: source lot numbers
    source_lot_ids = list({s.source_lot_id for s in sources})
    source_lots = {}
    if source_lot_ids:
        rows = db.query(Lot.id, Lot.lot_number).filter(Lot.id.in_(source_lot_ids)).all()
        source_lots = {r.id: r.lot_number for r in rows}

    # Batch: antibody names for components
    ab_ids = {c.antibody_id for c in components if c.antibody_id}
    ab_map = _antibody_name_map(db, ab_ids)

    # Batch: QC approver names
    approver_ids = {cl.qc_approved_by for cl in lots if cl.qc_approved_by}
    creator_ids = {cl.created_by for cl in lots if cl.created_by}
    user_map = _resolve_user_map(db, approver_ids | creator_ids)

    # Batch: renewal history from audit log
    renewal_logs = (
        db.query(AuditLog)
        .filter(
            AuditLog.entity_type == "cocktail_lot",
            AuditLog.entity_id.in_(lot_ids),
            AuditLog.action == "cocktail_lot.renewed",
        )
        .order_by(AuditLog.created_at)
        .all()
    )
    audit_user_ids = {a.user_id for a in renewal_logs}
    user_map.update(_resolve_user_map(db, audit_user_ids - set(user_map.keys())))

    renewals_by_lot: dict[UUID, list[str]] = {}
    renewal_counter: dict[UUID, int] = {}
    for a in renewal_logs:
        renewal_counter[a.entity_id] = renewal_counter.get(a.entity_id, 0) + 1
        n = renewal_counter[a.entity_id]
        who = user_map.get(a.user_id, "?")
        renewals_by_lot.setdefault(a.entity_id, []).append(
            f"#{n}: {_fmt_date(a.created_at)} by {who}"
        )

    result = []
    for cl in lots:
        recipe = recipe_map.get(cl.recipe_id)
        recipe_name = recipe.name if recipe else ""
        lot_sources = sources_by_lot.get(cl.id, [])

        # Build components detail: one line per component
        # Format: "Name (vol uL) -> LOT" or "Name (vol uL)" for free text without source
        comps = comps_by_recipe.get(cl.recipe_id, [])
        comp_details = []
        for comp in comps:
            # Component name: antibody name or free text
            if comp.antibody_id:
                name = ab_map.get(comp.antibody_id, "?")
            else:
                name = comp.free_text_name or "?"

            # Add volume if available
            if comp.volume_ul is not None:
                name += f" ({comp.volume_ul} uL)"

            # Find matching source lot for this component
            src = next((s for s in lot_sources if s.component_id == comp.id), None)
            if src:
                src_lot = source_lots.get(src.source_lot_id, "?")
                comp_details.append(f"{name} -> {src_lot}")
            else:
                comp_details.append(name)

        renewal_history = renewals_by_lot.get(cl.id, [])

        result.append({
            "recipe_name": recipe_name,
            "lot_number": cl.lot_number,
            "preparation_date": _fmt_date(cl.preparation_date),
            "expiration_date": _fmt_date(cl.expiration_date),
            "qc_status": cl.qc_status.value if cl.qc_status else "",
            "qc_approved_by": user_map.get(cl.qc_approved_by, "") if cl.qc_approved_by else "",
            "qc_approved_at": _fmt_date(cl.qc_approved_at),
            "renewal_count": cl.renewal_count,
            "renewal_history": "\n".join(renewal_history) if renewal_history else "",
            "test_count": cl.test_count if cl.test_count is not None else "",
            "status": cl.status.value if cl.status else "",
            "created_by": user_map.get(cl.created_by, "") if cl.created_by else "",
            "components": "\n".join(comp_details),
        })

    return result


def get_cocktail_lot_range(
    db: Session,
    *,
    lab_id: UUID,
    recipe_id: UUID | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Earliest and latest preparation date of the lab's cocktail batches (optionally one recipe), to bound the report's date picker."""
    q = db.query(
        sa_func.min(CocktailLot.preparation_date),
        sa_func.max(CocktailLot.preparation_date),
    ).filter(CocktailLot.lab_id == lab_id)
    if recipe_id:
        q = q.filter(CocktailLot.recipe_id == recipe_id)
    row = q.one()
    return row[0], row[1]


# ── On-Hand Reagents ────────────────────────────────────────────────────


def stock_status(lot: Lot, today: date) -> str:
    """Whether the lot's sealed vials count as usable stock, and if not, why.

    Mirrors ``order_service.usable_lot_filters``: archived, failed and
    expired lots don't count. A pending lot counts but can't be opened
    without an override, so it gets its own label.
    """
    if lot.is_archived:
        return "Archived"
    if lot.qc_status == QCStatus.FAILED:
        return "Failed QC"
    if lot.expiration_date and lot.expiration_date < today:
        return "Expired"
    if lot.qc_status == QCStatus.PENDING:
        return "Pending QC"
    return "Usable"


def get_on_hand_data(
    db: Session,
    *,
    lab_id: UUID,
    antibody_id: UUID | None = None,
    today: date | None = None,
) -> list[dict]:
    """One row per lot with vials still on hand (sealed or opened), as of today.

    Rows are sorted by antibody, then earliest expiry first (the order the
    lab should use them), with undated lots last. Each row lists where the
    sealed vials are stored, so an inspector or a stock count can find them.
    """
    today = today or date.today()
    query = (
        db.query(Vial, Lot)
        .join(Lot, Lot.id == Vial.lot_id)
        .filter(Lot.lab_id == lab_id, Vial.status.in_((VialStatus.SEALED, VialStatus.OPENED)))
    )
    if antibody_id:
        query = query.filter(Lot.antibody_id == antibody_id)
    pairs = query.all()
    if not pairs:
        return []

    vials_by_lot: dict[UUID, list[Vial]] = {}
    lots_by_id: dict[UUID, Lot] = {}
    for v, lot in pairs:
        vials_by_lot.setdefault(lot.id, []).append(v)
        lots_by_id[lot.id] = lot
    lots = list(lots_by_id.values())

    # The cells come from this lab's vials, so the lookup needs no further lab filter.
    cell_ids = {v.location_cell_id for v, _ in pairs if v.location_cell_id}
    cell_locations: dict[UUID, tuple[str, tuple[int, int], str]] = {}
    if cell_ids:
        rows = (
            db.query(StorageCell.id, StorageCell.row, StorageCell.col, StorageCell.label, StorageUnit.name)
            .join(StorageUnit, StorageUnit.id == StorageCell.storage_unit_id)
            .filter(StorageCell.id.in_(cell_ids))
            .all()
        )
        cell_locations = {r.id: (r.name, (r.row, r.col), r.label or "") for r in rows}

    ab_ids = {lot.antibody_id for lot in lots}
    ab_map = _antibody_name_map(db, ab_ids)
    ab_full = _antibody_full_map(db, ab_ids)

    def sort_key(lot: Lot):
        return (ab_full.get(lot.antibody_id, ""), lot.expiration_date is None, lot.expiration_date or date.max)

    result = []
    for lot in sorted(lots, key=sort_key):
        lot_vials = vials_by_lot[lot.id]
        cells_by_unit: dict[str, list[tuple[tuple[int, int], str]]] = {}
        for v in lot_vials:
            if v.status == VialStatus.SEALED and v.location_cell_id in cell_locations:
                unit, position, label = cell_locations[v.location_cell_id]
                cells_by_unit.setdefault(unit, []).append((position, label))
        # Grid order (A2 before A10), the order someone pulling the vials would scan the box.
        location = "; ".join(
            f"{unit}: {', '.join(label for _, label in sorted(cells))}" for unit, cells in sorted(cells_by_unit.items())
        )
        days_left = (lot.expiration_date - today).days if lot.expiration_date else None
        result.append({
            "antibody": ab_map.get(lot.antibody_id, ""),
            "antibody_full": ab_full.get(lot.antibody_id, ""),
            "lot_number": lot.lot_number,
            "expiration": _fmt_date(lot.expiration_date),
            "days_to_expiry": "" if days_left is None else days_left,
            "qc_status": lot.qc_status.value.title(),
            "status": stock_status(lot, today),
            "sealed": sum(1 for v in lot_vials if v.status == VialStatus.SEALED),
            "opened": sum(1 for v in lot_vials if v.status == VialStatus.OPENED),
            "location": location,
        })
    return result
