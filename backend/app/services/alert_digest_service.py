"""Daily alert digest: lots about to expire and lots waiting for QC.

The hourly cron calls ``build_alert_digests`` once a day (its 11:00 UTC run). Each lab's
supervisors and admins get one email that lists the lots that started
expiring soon (within the lab's "Expiry warning" days) and the lots that
arrived and are waiting for QC. Every lot is listed once: the job stamps
``expiry_alert_sent_at`` or ``qc_alert_sent_at`` on it, so a rerun or the
next day's run only reports what is new. Changing a lot's expiration date or
putting it back to pending QC clears the stamp, so the lot is reported again.

The stamps are delivery bookkeeping rather than lab data, so they are not
written to the audit log.
"""

from datetime import date, datetime, timedelta, timezone
from html import escape

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.models import Antibody, Lab, Lot, QCStatus, User, UserRole, Vial, VialStatus
from app.services.order_email import OrderEmail
from app.services.email import email_logo_html
from app.services.labels import antibody_label
from app.services.order_service import trial_has_ended

# Matches DEFAULT_EXPIRY_WARN_DAYS in the frontend, used when a lab never changed the setting.
DEFAULT_EXPIRY_WARN_DAYS = 30

# Supervisors and admins approve QC and act on expiring stock.
RECIPIENT_ROLES = (UserRole.LAB_ADMIN, UserRole.SUPERVISOR)


def _expiring_lots(db: Session, lab: Lab, today: date) -> list[tuple[Lot, int]]:
    """Unreported lots expiring within the lab's warning window, with their vials still on hand.

    Lots with nothing left to use (no sealed or opened vials), failed lots and
    archived lots are left out, since nobody needs to act on them.
    """
    window = (lab.settings or {}).get("expiry_warn_days") or DEFAULT_EXPIRY_WARN_DAYS
    on_hand = func.count(Vial.id)
    return (
        db.query(Lot, on_hand)
        .join(Vial, Vial.lot_id == Lot.id)
        .filter(
            Lot.lab_id == lab.id,
            Vial.lab_id == lab.id,
            Vial.status.in_((VialStatus.SEALED, VialStatus.OPENED)),
            Lot.is_archived.is_(False),
            Lot.qc_status != QCStatus.FAILED,
            Lot.expiration_date >= today,
            Lot.expiration_date <= today + timedelta(days=window),
            Lot.expiry_alert_sent_at.is_(None),
        )
        .group_by(Lot.id)
        .order_by(Lot.expiration_date, Lot.lot_number)
        .all()
    )


def _lots_waiting_for_qc(db: Session, lab: Lab) -> list[Lot]:
    """Unreported lots still pending QC, oldest first."""
    return (
        db.query(Lot)
        .filter(
            Lot.lab_id == lab.id,
            Lot.qc_status == QCStatus.PENDING,
            Lot.is_archived.is_(False),
            Lot.qc_alert_sent_at.is_(None),
        )
        .order_by(Lot.created_at, Lot.lot_number)
        .all()
    )


def _label(db: Session, lot: Lot) -> str:
    ab = db.query(Antibody).filter(Antibody.id == lot.antibody_id, Antibody.lab_id == lot.lab_id).first()
    return f"{antibody_label(ab)} lot {lot.lot_number}"


def _subject(expiring: int, waiting: int) -> str:
    parts = []
    if expiring:
        parts.append(f"{expiring} {'lot' if expiring == 1 else 'lots'} expiring soon")
    if waiting:
        parts.append(f"{waiting} {'lot' if waiting == 1 else 'lots'} waiting for QC")
    return "LabAid: " + ", ".join(parts)


def _html(lab: Lab, expiring_rows: list[str], waiting_rows: list[str]) -> str:
    """Render the digest; every row is already escaped."""
    sections = ""
    if expiring_rows:
        sections += "<h3>Expiring soon</h3><ul>" + "".join(f"<li>{r}</li>" for r in expiring_rows) + "</ul>"
    if waiting_rows:
        sections += "<h3>Waiting for QC</h3><ul>" + "".join(f"<li>{r}</li>" for r in waiting_rows) + "</ul>"
    return (
        '<div style="font-family:sans-serif;max-width:520px;margin:0 auto;padding:32px">' + email_logo_html() +
        f"<h2>Daily alerts for {escape(lab.name)}</h2>{sections}"
        f'<p style="text-align:center;margin:32px 0">'
        f'<a href="{settings.APP_URL}/inventory" style="background:#4338CA;color:#fff;padding:12px 28px;'
        'border-radius:6px;text-decoration:none;font-weight:600">Open Reagents</a></p>'
        '<p style="color:#666;font-size:13px">Each lot is listed once. A lab admin can turn these emails off '
        "or change the expiry warning days in Settings.</p>"
        "</div>"
    )


def build_alert_digests(db: Session, today: date | None = None) -> list[OrderEmail]:
    """Build each lab's digest emails and stamp the lots they report.

    Skipped labs: demo labs (visitors trying the app never get email),
    deleted, suspended or read-only labs whose trial ended, labs that turned
    "daily_alert_email" off, and labs with no active supervisor or admin.
    Lots in a skipped lab are not stamped, so they are reported once the lab
    can receive the digest. The caller commits and then sends the emails.
    """
    now = datetime.now(timezone.utc)
    today = today or now.date()
    emails: list[OrderEmail] = []
    labs = db.query(Lab).filter(
        Lab.is_active.is_(True), Lab.deleted_at.is_(None), Lab.is_demo.is_(False),
    ).all()
    for lab in labs:
        if trial_has_ended(lab, now) or not (lab.settings or {}).get("daily_alert_email", True):
            continue
        recipients = (
            db.query(User)
            .filter(User.lab_id == lab.id, User.is_active.is_(True), User.role.in_(RECIPIENT_ROLES))
            .order_by(User.created_at, User.id)
            .all()
        )
        if not recipients:
            continue
        expiring = _expiring_lots(db, lab, today)
        waiting = _lots_waiting_for_qc(db, lab)
        if not expiring and not waiting:
            continue

        expiring_rows = []
        for lot, on_hand in expiring:
            days = (lot.expiration_date - today).days
            when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            vials = "vial" if on_hand == 1 else "vials"
            expiring_rows.append(
                f"{escape(_label(db, lot))} expires {when} ({lot.expiration_date.isoformat()}), "
                f"{on_hand} {vials} on hand"
            )
            lot.expiry_alert_sent_at = now
        waiting_rows = []
        for lot in waiting:
            received = f", received {lot.created_at.date().isoformat()}" if lot.created_at else ""
            waiting_rows.append(f"{escape(_label(db, lot))}{received}")
            lot.qc_alert_sent_at = now

        subject = _subject(len(expiring_rows), len(waiting_rows))
        html = _html(lab, expiring_rows, waiting_rows)
        emails += [OrderEmail(to=user.email, subject=subject, html=html) for user in recipients]
    return emails
