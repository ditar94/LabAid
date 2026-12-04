"""Reports router for compliance exports (CSV + PDF downloads and JSON previews)."""

import re
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import Antibody, CocktailLot, Lab, Lot, User, UserRole
from app.services.csv_renderer import (
    prepend_report_header,
    render_audit_trail_csv,
    render_cocktail_lot_csv,
    render_lot_activity_csv,
    render_on_hand_csv,
    render_orders_report_csv,
    render_spend_report_csv,
    render_usage_csv,
    render_usage_trend_csv,
    render_admin_activity_csv,
)
from app.services.pdf_renderer import (
    render_audit_trail_pdf,
    render_cocktail_lot_pdf,
    render_lot_activity_pdf,
    render_on_hand_pdf,
    render_orders_report_pdf,
    render_spend_report_pdf,
    render_usage_pdf,
    render_usage_trend_pdf,
    render_admin_activity_pdf,
)
from app.services.labels import antibody_label
from app.services.order_service import orders_report
from app.services.spend_report_service import spend_lines, spend_summary
from app.services.report_service import (
    get_audit_trail_data,
    get_cocktail_lot_data,
    get_cocktail_lot_range,
    get_lot_activity_data,
    get_lot_activity_range,
    get_on_hand_data,
    get_usage_data,
    get_usage_range,
    get_usage_trend_data,
    get_admin_activity_data,
    get_admin_activity_range,
)

router = APIRouter(prefix="/api/reports", tags=["reports"])

PREVIEW_LIMIT = 50

# All lab roles can view reports (reports are read-only).
# Admin-activity stays restricted to SUPER_ADMIN / LAB_ADMIN.
_REPORT_ROLES = (
    UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR,
    UserRole.TECH, UserRole.READ_ONLY,
)
_ADMIN_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN)
# Spend shows prices and budget totals, which labs keep with the people who
# approve orders.
_MANAGER_ROLES = (UserRole.SUPER_ADMIN, UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def _lab_name(db: Session, lab_id: UUID) -> str:
    """The lab's name for report headers; "Lab" if it can't be found."""
    lab = db.query(Lab).filter(Lab.id == lab_id).first()
    return lab.name if lab else "Lab"


def _antibody_display(db: Session, lab_id: UUID, antibody_id: UUID | None) -> str:
    """Resolve antibody name for report headers/filenames. Empty if None or not in this lab."""
    if not antibody_id:
        return ""
    ab = db.query(Antibody).filter(Antibody.id == antibody_id, Antibody.lab_id == lab_id).first()
    return antibody_label(ab) or ""


def _lot_number(db: Session, lab_id: UUID, lot_id: UUID | None) -> str | None:
    """Resolve a lot number for report filenames. None if not given or not in this lab."""
    if not lot_id:
        return None
    lot = db.query(Lot.lot_number).filter(Lot.id == lot_id, Lot.lab_id == lab_id).first()
    return lot.lot_number if lot else None


def _slug(text: str, max_len: int = 40) -> str:
    """Make text safe for a download filename: spaces and punctuation become dashes, cut to
    a length browsers handle.
    """
    return re.sub(r"[^A-Za-z0-9_-]", "-", text.replace(" ", "-"))[:max_len]


def _format_local_time(tz: str | None = None) -> str:
    """Format current time in user's timezone, falling back to server local."""
    if tz:
        try:
            now = datetime.now(ZoneInfo(tz))
            return now.strftime("%Y-%m-%d %H:%M %Z")
        except Exception:
            pass
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _date_range_part(date_from: date | None, date_to: date | None) -> str:
    """Format date range for filename.

    MonthPicker sends date_to as exclusive (1st of next month).
    Returns: "" (no range), "May2026" (single month), "2026" (full year),
    or "May2026-Jul2026" (multi-month range).
    """
    if not date_from and not date_to:
        return ""
    months = [
        "", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ]
    # Convert exclusive date_to to inclusive end month
    end = (date_to - timedelta(days=1)) if date_to else None
    if date_from and end:
        # Full year: Jan–Dec of same year
        if date_from.month == 1 and end.month == 12 and date_from.year == end.year:
            return str(date_from.year)
        # Single month
        if date_from.year == end.year and date_from.month == end.month:
            return f"{months[date_from.month]}{date_from.year}"
        # Multi-month range
        f = f"{months[date_from.month]}{date_from.year}"
        t = f"{months[end.month]}{end.year}"
        return f"{f}-{t}"
    if date_from:
        return f"{months[date_from.month]}{date_from.year}-Present"
    if end:
        return f"Through-{months[end.month]}{end.year}"
    return ""


def _report_filename(
    report_type: str, antibody_name: str, ext: str,
    date_from: date | None = None, date_to: date | None = None,
    lot_number: str | None = None,
) -> str:
    """Build filename: ReportType_Antibody[_LotXXX][_DateRange].ext"""
    ab_part = "AllAntibodies" if not antibody_name else _slug(antibody_name)
    parts = [report_type, ab_part]
    if lot_number:
        parts.append(f"Lot{_slug(lot_number, 20)}")
    date_part = _date_range_part(date_from, date_to)
    if date_part:
        parts.append(date_part)
    return f"{'_'.join(parts)}.{ext}"


def _file_response(content: bytes, media_type: str, filename: str):
    """Return bytes as a file download with the given name."""
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _csv_with_metadata(
    csv_bytes: bytes, report_title: str, lab_name: str,
    pulled_by: str, tz: str | None = None,
) -> bytes:
    """Put the lab / pulled by / generated rows on top of a CSV, matching the PDF header, so
    a spreadsheet on its own still shows its origin.
    """
    return prepend_report_header(csv_bytes, report_title, lab_name, pulled_by, _format_local_time(tz))


# ── Lot Activity ──────────────────────────────────────────────────────────


@router.get("/lot-activity/range")
def lot_activity_range(
    antibody_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Earliest and latest dates with data for the lot activity report, so the date picker
    opens on a range that has rows.
    """
    mn, mx = get_lot_activity_range(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    return {
        "min": mn.isoformat() if mn else None,
        "max": mx.isoformat() if mx else None,
    }


@router.get("/lot-activity/preview")
def lot_activity_preview(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the lot activity report (receipt, QC and first/last opened for each
    lot), plus the total row count, for the on-screen preview before downloading.
    """
    data = get_lot_activity_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/lot-activity/csv")
def lot_activity_csv(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the lot activity report (receipt, QC and first/last opened for each lot) as
    CSV, headed with the lab, who pulled it and when.
    """
    data = get_lot_activity_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    csv_bytes = render_lot_activity_csv(data, include_antibody=not antibody_id)
    csv_bytes = _csv_with_metadata(csv_bytes, "Lot Activity", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("LotActivity", ab_name, "csv", date_from, date_to, lot_num),
    )


@router.get("/lot-activity/pdf")
def lot_activity_pdf(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the lot activity report (receipt, QC and first/last opened for each lot) as
    a PDF with the standard report header and "do not alter" footer.
    """
    data = get_lot_activity_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_lot_activity_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("LotActivity", ab_name, "pdf", date_from, date_to, lot_num),
    )


# ── Usage Report ──────────────────────────────────────────────────────────


@router.get("/usage/range")
def usage_range(
    antibody_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Earliest and latest dates with data for the usage by lot report, so the date picker
    opens on a range that has rows.
    """
    mn, mx = get_usage_range(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    return {
        "min": mn.isoformat() if mn else None,
        "max": mx.isoformat() if mx else None,
    }


@router.get("/usage/preview")
def usage_preview(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the usage by lot report (vials received and used, average per week),
    plus the total row count, for the on-screen preview before downloading.
    """
    data = get_usage_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/usage/csv")
def usage_csv(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the usage by lot report (vials received and used, average per week) as CSV,
    headed with the lab, who pulled it and when.
    """
    data = get_usage_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    csv_bytes = render_usage_csv(data, include_antibody=not antibody_id)
    csv_bytes = _csv_with_metadata(csv_bytes, "Usage by Lot", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("UsageByLot", ab_name, "csv", date_from, date_to, lot_num),
    )


@router.get("/usage/pdf")
def usage_pdf(
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the usage by lot report (vials received and used, average per week) as a PDF
    with the standard report header and "do not alter" footer.
    """
    data = get_usage_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_usage_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("UsageByLot", ab_name, "pdf", date_from, date_to, lot_num),
    )


# ── Usage Trend (by Month) ───────────────────────────────────────────────


@router.get("/usage-trend/range")
def usage_trend_range(
    antibody_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Earliest and latest dates with data for the usage by month report, so the date picker
    opens on a range that has rows.
    """
    mn, mx = get_usage_range(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    return {
        "min": mn.isoformat() if mn else None,
        "max": mx.isoformat() if mx else None,
    }


@router.get("/usage-trend/preview")
def usage_trend_preview(
    antibody_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 200 months of the usage by month report, plus the total row count, for the
    on-screen preview before downloading.
    """
    data = get_usage_trend_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        date_from=date_from, date_to=date_to,
    )
    return {"rows": data[:200], "total": len(data)}


@router.get("/usage-trend/csv")
def usage_trend_csv(
    antibody_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the usage by month report as CSV, headed with the lab, who pulled it and when."""
    data = get_usage_trend_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    csv_bytes = render_usage_trend_csv(data, include_antibody=not antibody_id)
    csv_bytes = _csv_with_metadata(csv_bytes, "Usage by Month", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("UsageByMonth", ab_name, "csv", date_from, date_to),
    )


@router.get("/usage-trend/pdf")
def usage_trend_pdf(
    antibody_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the usage by month report as a PDF with the standard report header and "do
    not alter" footer.
    """
    data = get_usage_trend_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_usage_trend_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("UsageByMonth", ab_name, "pdf", date_from, date_to),
    )


# ── Admin Activity ────────────────────────────────────────────────────────


@router.get("/admin-activity/range")
def admin_activity_range(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_ADMIN_ROLES)),
):
    """Earliest and latest dates with data for the admin activity report, so the date picker
    opens on a range that has rows.
    """
    mn, mx = get_admin_activity_range(db, lab_id=current_user.lab_id)
    return {
        "min": mn.isoformat() if mn else None,
        "max": mx.isoformat() if mx else None,
    }


@router.get("/admin-activity/preview")
def admin_activity_preview(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_ADMIN_ROLES)),
):
    """First 50 rows of the admin activity report (user, role and settings changes); lab
    admins only, since it shows who changed access, plus the total row count, for the
    on-screen preview before downloading.
    """
    data = get_admin_activity_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
    )
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/admin-activity/csv")
def admin_activity_csv(
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_ADMIN_ROLES)),
):
    """Download the admin activity report (user, role and settings changes); lab admins
    only, since it shows who changed access as CSV, headed with the lab, who pulled it and
    when.
    """
    data = get_admin_activity_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
    )
    csv_bytes = render_admin_activity_csv(data)
    csv_bytes = _csv_with_metadata(csv_bytes, "Admin Activity", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("AdminActivity", "", "csv", date_from, date_to),
    )


@router.get("/admin-activity/pdf")
def admin_activity_pdf(
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_ADMIN_ROLES)),
):
    """Download the admin activity report (user, role and settings changes); lab admins
    only, since it shows who changed access as a PDF with the standard report header and "do
    not alter" footer.
    """
    data = get_admin_activity_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
    )
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_admin_activity_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("AdminActivity", "", "pdf", date_from, date_to),
    )


# ── Cocktail Lots ────────────────────────────────────────────────────────


@router.get("/cocktail-lots/range")
def cocktail_lots_range(
    recipe_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Earliest and latest dates with data for the cocktail lot report, so the date picker
    opens on a range that has rows.
    """
    mn, mx = get_cocktail_lot_range(db, lab_id=current_user.lab_id, recipe_id=recipe_id)
    return {
        "min": mn.isoformat() if mn else None,
        "max": mx.isoformat() if mx else None,
    }


@router.get("/cocktail-lots/preview")
def cocktail_lots_preview(
    recipe_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the cocktail lot report (each prepared batch, its QC and component
    lots), plus the total row count, for the on-screen preview before downloading.
    """
    data = get_cocktail_lot_data(
        db, lab_id=current_user.lab_id, recipe_id=recipe_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/cocktail-lots/csv")
def cocktail_lots_csv(
    recipe_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the cocktail lot report (each prepared batch, its QC and component lots) as
    CSV, headed with the lab, who pulled it and when.
    """
    data = get_cocktail_lot_data(
        db, lab_id=current_user.lab_id, recipe_id=recipe_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    csv_bytes = render_cocktail_lot_csv(data)
    csv_bytes = _csv_with_metadata(csv_bytes, "Cocktail Lots", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("CocktailLots", "", "csv", date_from, date_to),
    )


@router.get("/cocktail-lots/pdf")
def cocktail_lots_pdf(
    recipe_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the cocktail lot report (each prepared batch, its QC and component lots) as
    a PDF with the standard report header and "do not alter" footer.
    """
    data = get_cocktail_lot_data(
        db, lab_id=current_user.lab_id, recipe_id=recipe_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_cocktail_lot_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("CocktailLots", "", "pdf", date_from, date_to),
    )


# ── Audit Trail ───────────────────────────────────────────────────────────


@router.get("/audit-trail/preview")
def audit_trail_preview(
    date_from: date | None = None,
    date_to: date | None = None,
    entity_type: str | None = None,
    action: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the audit trail report (every recorded change), plus the total row
    count, for the on-screen preview before downloading.
    """
    data = get_audit_trail_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
        entity_type=entity_type, action=action,
    )
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/audit-trail/csv")
def audit_trail_csv(
    date_from: date | None = None,
    date_to: date | None = None,
    entity_type: str | None = None,
    action: str | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the audit trail report (every recorded change) as CSV, headed with the lab,
    who pulled it and when.
    """
    data = get_audit_trail_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
        entity_type=entity_type, action=action,
    )
    csv_bytes = render_audit_trail_csv(data)
    csv_bytes = _csv_with_metadata(csv_bytes, "Audit Trail", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(
        csv_bytes, "text/csv",
        _report_filename("AuditTrail", "", "csv", date_from, date_to),
    )


@router.get("/audit-trail/pdf")
def audit_trail_pdf(
    date_from: date | None = None,
    date_to: date | None = None,
    entity_type: str | None = None,
    action: str | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the audit trail report (every recorded change) as a PDF with the standard
    report header and "do not alter" footer.
    """
    data = get_audit_trail_data(
        db, lab_id=current_user.lab_id, date_from=date_from, date_to=date_to,
        entity_type=entity_type, action=action,
    )
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_audit_trail_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _report_filename("AuditTrail", "", "pdf", date_from, date_to),
    )


# ── On-Hand Reagents ────────────────────────────────────────────────────
# A snapshot of what is on the shelf right now, so there is no date range.


def _on_hand_filename(antibody_name: str, ext: str) -> str:
    """Download name for the on-hand report, dated today because it is a snapshot of current
    stock rather than a date range.
    """
    ab_part = _slug(antibody_name) if antibody_name else "AllAntibodies"
    return f"OnHandInventory_{ab_part}_{date.today().isoformat()}.{ext}"


@router.get("/on-hand/preview")
def on_hand_preview(
    antibody_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the on-hand reagents report (what is in stock now, by lot), plus the
    total row count, for the on-screen preview before downloading.
    """
    data = get_on_hand_data(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/on-hand/csv")
def on_hand_csv(
    antibody_id: UUID | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the on-hand reagents report (what is in stock now, by lot) as CSV, headed
    with the lab, who pulled it and when.
    """
    data = get_on_hand_data(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    csv_bytes = render_on_hand_csv(data, include_antibody=not antibody_id)
    csv_bytes = _csv_with_metadata(csv_bytes, "On-Hand Reagents", _lab_name(db, current_user.lab_id), current_user.full_name, tz)
    return _file_response(csv_bytes, "text/csv", _on_hand_filename(_antibody_display(db, current_user.lab_id, antibody_id), "csv"))


@router.get("/on-hand/pdf")
def on_hand_pdf(
    antibody_id: UUID | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the on-hand reagents report (what is in stock now, by lot) as a PDF with the
    standard report header and "do not alter" footer.
    """
    data = get_on_hand_data(db, lab_id=current_user.lab_id, antibody_id=antibody_id)
    lab_name = _lab_name(db, current_user.lab_id)
    return _file_response(
        render_on_hand_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz),
        "application/pdf", _on_hand_filename(_antibody_display(db, current_user.lab_id, antibody_id), "pdf"),
    )


# ── Orders ───────────────────────────────────────────────────────────────


def _orders_data(db: Session, user: User, date_from, date_to, antibody_id, vendor, status) -> list[dict]:
    """Rows for the orders report with the user's own lab and the page's filters."""
    return orders_report(
        db, user.lab_id, date_from=date_from, date_to=date_to, antibody_id=antibody_id, vendor=vendor, status=status,
    )


def _orders_filename(db: Session, user: User, antibody_id, date_from, date_to, ext: str) -> str:
    """Download name for the orders report, naming the antibody and date range when filtered."""
    return _report_filename("Orders", _antibody_display(db, user.lab_id, antibody_id), ext, date_from, date_to)


@router.get("/orders/preview")
def orders_preview(
    date_from: date | None = None,
    date_to: date | None = None,
    antibody_id: UUID | None = None,
    vendor: str | None = None,
    status: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """First 50 rows of the orders report (what was requested, ordered and received, with
    prices), plus the total row count, for the on-screen preview before downloading.
    """
    data = _orders_data(db, current_user, date_from, date_to, antibody_id, vendor, status)
    return {"rows": data[:PREVIEW_LIMIT], "total": len(data)}


@router.get("/orders/csv")
def orders_csv(
    date_from: date | None = None,
    date_to: date | None = None,
    antibody_id: UUID | None = None,
    vendor: str | None = None,
    status: str | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the orders report (what was requested, ordered and received, with prices) as
    CSV, headed with the lab, who pulled it and when.
    """
    data = _orders_data(db, current_user, date_from, date_to, antibody_id, vendor, status)
    csv_bytes = _csv_with_metadata(
        render_orders_report_csv(data), "Orders", _lab_name(db, current_user.lab_id), current_user.full_name, tz,
    )
    return _file_response(csv_bytes, "text/csv", _orders_filename(db, current_user, antibody_id, date_from, date_to, "csv"))


@router.get("/orders/pdf")
def orders_pdf(
    date_from: date | None = None,
    date_to: date | None = None,
    antibody_id: UUID | None = None,
    vendor: str | None = None,
    status: str | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the orders report (what was requested, ordered and received, with prices) as
    a PDF with the standard report header and "do not alter" footer.
    """
    data = _orders_data(db, current_user, date_from, date_to, antibody_id, vendor, status)
    pdf = render_orders_report_pdf(data, _lab_name(db, current_user.lab_id), pulled_by=current_user.full_name, tz=tz)
    return _file_response(pdf, "application/pdf", _orders_filename(db, current_user, antibody_id, date_from, date_to, "pdf"))


# ── Spend ────────────────────────────────────────────────────────────────


def _spend(db: Session, user: User, date_from, date_to, tz) -> tuple[dict, list[dict]]:
    """The spend summary and its order lines for the user's own lab, in the lab's time zone."""
    lines = spend_lines(db, [user.lab_id], date_from=date_from, date_to=date_to, tz=tz)
    return spend_summary(lines), lines


def _spend_filename(date_from, date_to, ext: str) -> str:
    """Spend_Nov2026.csv: the spend report covers every item, so there's no reagent part."""
    period = _date_range_part(date_from, date_to)
    return f"Spend_{period}.{ext}" if period else f"Spend.{ext}"


@router.get("/spend/preview")
def spend_preview(
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_MANAGER_ROLES)),
):
    """The spend report's totals (overall, by month, vendor and category) and its first 50
    order lines, for the on-screen view. Supervisors and above, since it shows prices.
    """
    summary, lines = _spend(db, current_user, date_from, date_to, tz)
    return {"summary": summary, "rows": lines[:PREVIEW_LIMIT], "total": len(lines)}


@router.get("/spend/csv")
def spend_csv(
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_MANAGER_ROLES)),
):
    """Download the spend report (order spend by month, vendor and category); supervisors
    and above, since it shows prices and budget totals as CSV, headed with the lab, who
    pulled it and when.
    """
    summary, lines = _spend(db, current_user, date_from, date_to, tz)
    csv_bytes = _csv_with_metadata(
        render_spend_report_csv(summary, lines), "Spend", _lab_name(db, current_user.lab_id), current_user.full_name, tz,
    )
    return _file_response(csv_bytes, "text/csv", _spend_filename(date_from, date_to, "csv"))


@router.get("/spend/pdf")
def spend_pdf(
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_MANAGER_ROLES)),
):
    """Download the spend report (order spend by month, vendor and category); supervisors
    and above, since it shows prices and budget totals as a PDF with the standard report
    header and "do not alter" footer.
    """
    summary, lines = _spend(db, current_user, date_from, date_to, tz)
    period = _date_range_part(date_from, date_to)
    pdf = render_spend_report_pdf(
        summary, lines, _lab_name(db, current_user.lab_id), pulled_by=current_user.full_name,
        subtitle=f"Period: {period}" if period else "", tz=tz,
    )
    return _file_response(pdf, "application/pdf", _spend_filename(date_from, date_to, "pdf"))


# ── Report Export (with QC documents) ────────────────────────────────────


@router.get("/lot-activity/export")
def lot_activity_export(
    format: str = "zip",
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the lot activity report together with each lot's QC documents: a zip of the
    report plus files, or (format=combined_pdf) one combined PDF for an inspector.
    """
    from app.services.report_export_service import (
        build_combined_pdf, build_export_zip, fetch_qc_documents,
    )

    data = get_lot_activity_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    lab_name = _lab_name(db, current_user.lab_id)
    report_pdf = render_lot_activity_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz)

    # Fetch QC docs for relevant lots
    lots_q = db.query(Lot.id).filter(Lot.lab_id == current_user.lab_id)
    if antibody_id:
        lots_q = lots_q.filter(Lot.antibody_id == antibody_id)
    if lot_id:
        lots_q = lots_q.filter(Lot.id == lot_id)
    relevant_lot_ids = [r[0] for r in lots_q.all()]
    docs = fetch_qc_documents(db, current_user.lab_id, relevant_lot_ids)

    report_fn = _report_filename("LotActivity", ab_name, "pdf", date_from, date_to, lot_num)
    if format == "combined_pdf":
        combined = build_combined_pdf(report_pdf, docs)
        return _file_response(
            combined, "application/pdf",
            _report_filename("LotActivity_WithDocs", ab_name, "pdf", date_from, date_to, lot_num),
        )
    else:
        zip_bytes = build_export_zip(report_pdf, report_fn, docs)
        return _file_response(
            zip_bytes, "application/zip",
            _report_filename("LotActivity_WithDocs", ab_name, "zip", date_from, date_to, lot_num),
        )


@router.get("/usage/export")
def usage_export(
    format: str = "zip",
    antibody_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the usage by lot report together with the lots' QC documents, as a zip or
    (format=combined_pdf) one combined PDF.
    """
    from app.services.report_export_service import (
        build_combined_pdf, build_export_zip, fetch_qc_documents,
    )

    data = get_usage_data(
        db, lab_id=current_user.lab_id, antibody_id=antibody_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    ab_name = _antibody_display(db, current_user.lab_id, antibody_id)
    lot_num = _lot_number(db, current_user.lab_id, lot_id)
    lab_name = _lab_name(db, current_user.lab_id)
    report_pdf = render_usage_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz)

    lots_q = db.query(Lot.id).filter(Lot.lab_id == current_user.lab_id)
    if antibody_id:
        lots_q = lots_q.filter(Lot.antibody_id == antibody_id)
    if lot_id:
        lots_q = lots_q.filter(Lot.id == lot_id)
    relevant_lot_ids = [r[0] for r in lots_q.all()]
    docs = fetch_qc_documents(db, current_user.lab_id, relevant_lot_ids)

    report_fn = _report_filename("UsageByLot", ab_name, "pdf", date_from, date_to, lot_num)
    if format == "combined_pdf":
        combined = build_combined_pdf(report_pdf, docs)
        return _file_response(
            combined, "application/pdf",
            _report_filename("UsageByLot_WithDocs", ab_name, "pdf", date_from, date_to, lot_num),
        )
    else:
        zip_bytes = build_export_zip(report_pdf, report_fn, docs)
        return _file_response(
            zip_bytes, "application/zip",
            _report_filename("UsageByLot_WithDocs", ab_name, "zip", date_from, date_to, lot_num),
        )


@router.get("/cocktail-lots/export")
def cocktail_lots_export(
    format: str = "zip",
    recipe_id: UUID | None = None,
    lot_id: UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_REPORT_ROLES)),
):
    """Download the cocktail lot report together with each batch's QC documents, as a zip or
    (format=combined_pdf) one combined PDF.
    """
    from app.services.report_export_service import (
        build_combined_pdf, build_export_zip, fetch_cocktail_qc_documents,
    )

    data = get_cocktail_lot_data(
        db, lab_id=current_user.lab_id, recipe_id=recipe_id,
        lot_id=lot_id, date_from=date_from, date_to=date_to,
    )
    lab_name = _lab_name(db, current_user.lab_id)
    report_pdf = render_cocktail_lot_pdf(data, lab_name, pulled_by=current_user.full_name, tz=tz)

    lots_q = db.query(CocktailLot.id).filter(CocktailLot.lab_id == current_user.lab_id)
    if recipe_id:
        lots_q = lots_q.filter(CocktailLot.recipe_id == recipe_id)
    if lot_id:
        lots_q = lots_q.filter(CocktailLot.id == lot_id)
    if date_from:
        lots_q = lots_q.filter(CocktailLot.preparation_date >= date_from)
    if date_to:
        lots_q = lots_q.filter(CocktailLot.preparation_date <= date_to)
    relevant_ids = [r[0] for r in lots_q.all()]
    docs = fetch_cocktail_qc_documents(db, current_user.lab_id, relevant_ids)

    report_fn = _report_filename("CocktailLots", "", "pdf", date_from, date_to)
    if format == "combined_pdf":
        combined = build_combined_pdf(report_pdf, docs)
        return _file_response(
            combined, "application/pdf",
            _report_filename("CocktailLots_WithDocs", "", "pdf", date_from, date_to),
        )
    else:
        zip_bytes = build_export_zip(report_pdf, report_fn, docs)
        return _file_response(
            zip_bytes, "application/zip",
            _report_filename("CocktailLots_WithDocs", "", "zip", date_from, date_to),
        )
