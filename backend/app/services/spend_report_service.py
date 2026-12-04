"""Monthly spend report: what the lab spent on orders, by month, vendor and category.

Spend comes from the price on each order (``unit_price`` times ``quantity``),
counted in the month the order was placed with the vendor. Requests that were
never placed, and orders rejected or cancelled, are not spend. An order with no
price is still listed and counted as unpriced, so the report shows how complete
the total is instead of quietly under-reporting it.

Every function takes a list of lab ids rather than one lab, so a later
organization view can total several labs with the same code; callers must pass
only labs the user may see.
"""

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import Antibody, Lab, ReagentOrder, ReagentOrderStatus, Supply, User, UserRole
from app.services.email import email_logo_html
from app.services.labels import antibody_label
from app.services.order_email import OrderEmail
from app.services.order_service import trial_has_ended

# Placed orders still on their way count as spend: the lab committed the money
# when it sent the PO, which is how a lab budget is tracked.
SPEND_STATUSES = (ReagentOrderStatus.ORDERED, ReagentOrderStatus.BACKORDERED, ReagentOrderStatus.RECEIVED)

REAGENTS_CATEGORY = "Reagents"
UNCATEGORIZED_SUPPLIES = "Supplies (no category)"
OTHER_CATEGORY = "Other items"
NO_VENDOR = "No vendor"

# Lab admins own the budget, so they get the monthly email.
EMAIL_ROLES = (UserRole.LAB_ADMIN,)
# Lab setting that remembers the last month emailed, so a rerun of the cron sends nothing twice.
SENT_MONTH_KEY = "spend_report_sent_month"


def _zone(tz: str | None) -> ZoneInfo | timezone:
    """The lab's time zone, or UTC when it has none or an unknown one, so a month boundary
    falls at the lab's own midnight.
    """
    if tz:
        try:
            return ZoneInfo(tz)
        except Exception:
            pass
    return timezone.utc


def _local_date(moment: datetime, zone) -> date:
    """The calendar day a moment falls on in the lab's time zone."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)  # SQLite drops the timezone
    return moment.astimezone(zone).date()


def _money(value: Decimal | None) -> str:
    """Format an amount with two decimals as the reports show it; no price stays blank
    instead of reading as $0.00.
    """
    return "" if value is None else f"{value:.2f}"


def spend_lines(
    db: Session,
    lab_ids: Sequence[UUID],
    *,
    date_from: date | None = None,
    date_to: date | None = None,
    tz: str | None = None,
) -> list[dict]:
    """Every placed order in the labs, newest first, with its month, vendor, category and total.

    ``date_from`` is inclusive and ``date_to`` exclusive (the Reports tab's
    month picker sends the first day after the last month chosen). Both are
    days in ``tz``, the viewer's time zone, so an order placed late on the
    last evening of a month lands in that month.
    """
    if not lab_ids:
        return []
    zone = _zone(tz)
    q = db.query(ReagentOrder).filter(
        ReagentOrder.lab_id.in_(lab_ids),
        ReagentOrder.status.in_(SPEND_STATUSES),
        ReagentOrder.ordered_at.isnot(None),
    )
    # Widen the database filter by a day each way; the exact local-day cut is made below.
    if date_from:
        q = q.filter(ReagentOrder.ordered_at >= datetime.combine(date_from - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc))
    if date_to:
        q = q.filter(ReagentOrder.ordered_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc))
    orders = q.all()

    ab_ids = {o.antibody_id for o in orders if o.antibody_id}
    supply_ids = {o.supply_id for o in orders if o.supply_id}
    antibodies = {
        a.id: a for a in db.query(Antibody).filter(Antibody.id.in_(ab_ids), Antibody.lab_id.in_(lab_ids)).all()
    } if ab_ids else {}
    supplies = {
        s.id: s for s in db.query(Supply).filter(Supply.id.in_(supply_ids), Supply.lab_id.in_(lab_ids)).all()
    } if supply_ids else {}

    lines = []
    for o in orders:
        ordered_on = _local_date(o.ordered_at, zone)
        if (date_from and ordered_on < date_from) or (date_to and ordered_on >= date_to):
            continue
        supply = supplies.get(o.supply_id)
        if o.antibody_id:
            item, category = antibody_label(antibodies.get(o.antibody_id)) or o.item_name or "", REAGENTS_CATEGORY
        elif o.supply_id:
            item = supply.name if supply else (o.item_name or "")
            category = (supply.category or "").strip() if supply else ""
            category = category or UNCATEGORIZED_SUPPLIES
        else:
            item, category = o.item_name or "", OTHER_CATEGORY
        total = o.unit_price * o.quantity if o.unit_price is not None else None
        lines.append({
            "lab_id": str(o.lab_id),
            "month": ordered_on.strftime("%Y-%m"),
            "ordered": ordered_on.isoformat(),
            "item": item,
            "vendor": (o.vendor or "").strip(),
            "category": category,
            "catalog_number": o.catalog_number or "",
            "quantity": o.quantity,
            "unit_price": _money(o.unit_price),
            "total": _money(total),
            "po_number": o.po_number or "",
            "cost_center": o.cost_center or "",
        })
    lines.sort(key=lambda r: (r["ordered"], r["item"].lower()), reverse=True)
    return lines


def _group(lines: list[dict], key) -> list[dict]:
    """Total the lines by ``key(line)``, merging names that differ only in case.

    A merged group shows its most used spelling ("BioLegend" over a one-off "biolegend").
    """
    groups: dict[str, dict] = {}
    spellings: dict[str, dict[str, int]] = {}
    for line in lines:
        name = key(line)
        g = groups.setdefault(name.lower(), {"name": name, "total": Decimal("0"), "orders": 0, "unpriced": 0})
        counts = spellings.setdefault(name.lower(), {})
        counts[name] = counts.get(name, 0) + 1
        g["orders"] += 1
        if line["total"]:
            g["total"] += Decimal(line["total"])
        else:
            g["unpriced"] += 1
    for k, g in groups.items():
        g["name"] = min(spellings[k], key=lambda n: (-spellings[k][n], n))
    return list(groups.values())


def _as_rows(groups: list[dict]) -> list[dict]:
    """Format each group's total for the API, after sorting has used the exact Decimal."""
    return [{**g, "total": _money(g["total"])} for g in groups]


def spend_summary(lines: list[dict]) -> dict:
    """Totals for the lines from ``spend_lines``: overall, by month (oldest first), by vendor and by category.

    Vendors and categories are sorted by spend, largest first. Amounts are
    strings with two decimals, the same as the order reports.
    """
    months = sorted(_group(lines, lambda r: r["month"]), key=lambda g: g["name"])
    vendors = sorted(_group(lines, lambda r: r["vendor"] or NO_VENDOR), key=lambda g: (-g["total"], g["name"].lower()))
    categories = sorted(_group(lines, lambda r: r["category"]), key=lambda g: (-g["total"], g["name"].lower()))
    total = sum((Decimal(r["total"]) for r in lines if r["total"]), Decimal("0"))
    return {
        "total": _money(total),
        "orders": len(lines),
        "unpriced": sum(1 for r in lines if not r["total"]),
        "by_month": _as_rows(months),
        "by_vendor": _as_rows(vendors),
        "by_category": _as_rows(categories),
    }


def month_label(month: str) -> str:
    """'2026-11' -> 'November 2026'."""
    return datetime.strptime(month, "%Y-%m").strftime("%B %Y")


# ── Monthly email ───────────────────────────────────────────────────────────


def _previous_month(today: date) -> tuple[date, date]:
    """First day of last month and first day of this month: the range the monthly email
    reports, start inclusive and end exclusive.
    """
    first_this = today.replace(day=1)
    first_last = (first_this - timedelta(days=1)).replace(day=1)
    return first_last, first_this


def _dollars(amount: str) -> str:
    """Show an amount with a dollar sign and thousands separators in the email."""
    return f"${Decimal(amount):,.2f}"


def _email_html(lab: Lab, month: str, summary: dict, previous_total: str) -> str:
    """Render the email; every lab-entered name is escaped here."""
    def table(title: str, rows: list[dict]) -> str:
        body = "".join(
            f'<tr><td style="padding:4px 0">{escape(r["name"])}</td>'
            f'<td style="padding:4px 0;text-align:right">'
            f'{"No price" if r["unpriced"] == r["orders"] else _dollars(r["total"])}</td></tr>'
            for r in rows[:5]
        )
        more = f'<p style="color:#666;font-size:13px">and {len(rows) - 5} more</p>' if len(rows) > 5 else ""
        return f'<h3>{title}</h3><table style="width:100%;border-collapse:collapse">{body}</table>{more}'

    compare = ""
    if Decimal(previous_total) > 0:
        compare = f'<p style="color:#666">The month before: {_dollars(previous_total)}</p>'
    unpriced = ""
    if summary["unpriced"]:
        n = summary["unpriced"]
        unpriced = (
            f'<p style="color:#92400E">{n} {"order has" if n == 1 else "orders have"} no price, so '
            f'the total leaves {"it" if n == 1 else "them"} out. Add the price on the order and it will be counted.</p>'
        )
    orders = summary["orders"]
    return (
        '<div style="font-family:sans-serif;max-width:520px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>{escape(lab.name)} spend for {month_label(month)}</h2>"
        f'<p style="font-size:28px;font-weight:700;margin:8px 0">{_dollars(summary["total"])}</p>'
        f'<p>{orders} {"order" if orders == 1 else "orders"} placed</p>{compare}{unpriced}'
        + table("By vendor", summary["by_vendor"])
        + table("By category", summary["by_category"])
        + f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}/reports" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Open Reports</a></p>'
        '<p style="color:#666;font-size:13px">Totals use the price on each order, in the month it was placed. '
        "A lab admin can turn this email off in Settings.</p>"
        "</div>"
    )


def build_monthly_spend_emails(db: Session, today: date | None = None) -> list[OrderEmail]:
    """Build last month's spend email for each lab's admins and record the month as sent.

    Skipped labs: demo, deleted, suspended or read-only after the trial,
    labs that turned "monthly_spend_email" off, labs that placed no orders
    last month, and labs already sent this month's email. Months are UTC.
    The caller commits and then sends the emails.
    """
    now = datetime.now(timezone.utc)
    today = today or now.date()
    start, end = _previous_month(today)
    month = start.strftime("%Y-%m")
    emails: list[OrderEmail] = []
    labs = db.query(Lab).filter(Lab.is_active.is_(True), Lab.deleted_at.is_(None), Lab.is_demo.is_(False)).all()
    for lab in labs:
        lab_settings = lab.settings or {}
        if trial_has_ended(lab, now) or not lab_settings.get("monthly_spend_email", True):
            continue
        if lab_settings.get(SENT_MONTH_KEY) == month:
            continue
        summary = spend_summary(spend_lines(db, [lab.id], date_from=start, date_to=end))
        if not summary["orders"]:
            continue
        recipients = (
            db.query(User)
            .filter(User.lab_id == lab.id, User.is_active.is_(True), User.role.in_(EMAIL_ROLES))
            .order_by(User.created_at, User.id)
            .all()
        )
        if not recipients:
            continue
        before = _previous_month(start)
        previous = spend_summary(spend_lines(db, [lab.id], date_from=before[0], date_to=before[1]))
        subject = f"LabAid: {lab.name} spend for {month_label(month)}"
        html = _email_html(lab, month, summary, previous["total"])
        emails += [OrderEmail(to=u.email, subject=subject, html=html) for u in recipients]
        lab.settings = {**lab_settings, SENT_MONTH_KEY: month}
    return emails
