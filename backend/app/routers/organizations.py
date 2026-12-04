"""Organizations: groups of labs that share people.

Super admins group existing labs; a lab admin can open a new sister site.
"""

import logging
from datetime import datetime, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session
from stripe._error import StripeError

from app.core.database import get_db
from app.middleware.auth import get_current_user, require_role
from app.models.models import Lab, Organization, User, UserRole
from app.routers.auth import limiter
from app.schemas.schemas import (
    LabOrganizationUpdate,
    LabOverviewRow,
    OrganizationCreate,
    OrganizationOut,
    SiteCreate,
    SiteOut,
)
from app.services import lab_seat_service, organization_overview_service, stripe_service

logger = logging.getLogger("labaid")

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


def _out(org: Organization) -> OrganizationOut:
    """Shape an organization for the API, leaving out labs that have been deleted."""
    return OrganizationOut(
        id=org.id,
        name=org.name,
        lab_ids=[lab.id for lab in org.labs if lab.deleted_at is None],
    )


@router.get("/overview", response_model=list[LabOverviewRow])
def organization_overview(
    tz: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Stock, QC, orders and this month's spend for every lab the person manages.

    Only labs where they hold an active lab admin or supervisor seat are
    included. ``tz`` is the viewer's time zone, so "this month" and "expiring"
    follow their calendar.
    """
    try:
        zone = ZoneInfo(tz) if tz else timezone.utc
    except Exception:
        zone = timezone.utc
    today = datetime.now(zone).date()
    return organization_overview_service.organization_overview(db, current_user, today, tz)


@router.post("/sites", response_model=SiteOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("5/minute")
def add_site(
    request: Request,
    body: SiteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.LAB_ADMIN)),
):
    """Open a sister site of the current lab, with the caller as its lab admin."""
    lab = db.get(Lab, current_user.lab_id)
    site = lab_seat_service.add_sister_lab(db, lab, body.name, current_user)
    payer = lab_seat_service.paying_lab(db, site)
    # Bill the site before committing, so a declined card or a Stripe outage
    # leaves no unpaid site behind.
    try:
        stripe_service.sync_site_items(payer, lab_seat_service.billed_site_count(db, payer))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except StripeError as exc:
        db.rollback()
        logger.error("Stripe error adding a site for lab %s: %s", payer.id, type(exc).__name__)
        raise HTTPException(
            status_code=402,
            detail=str(getattr(exc, "user_message", None) or "The site couldn't be billed. Please check your payment method."),
        )
    db.commit()
    return SiteOut(lab_id=site.id, lab_name=site.name)


@router.get("/", response_model=list[OrganizationOut])
def list_organizations(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """Every organization with its labs, for the super admin's grouping screen."""
    return [_out(org) for org in db.query(Organization).order_by(Organization.name)]


@router.post("/", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_organization(
    body: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """Create an empty organization (super admin only); labs are added with
    ``set_lab_organization``.

    Not audited here, since audit entries belong to a lab: each lab that joins records its
    own entry.
    """
    org = lab_seat_service.create_organization(db, body.name)
    db.commit()
    db.refresh(org)
    return _out(org)


@router.put("/labs/{lab_id}", response_model=OrganizationOut | None)
def set_lab_organization(
    lab_id: UUID,
    body: LabOrganizationUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    """Put a lab in an organization, or take it out with ``organization_id: null``."""
    lab = db.query(Lab).filter(Lab.id == lab_id, Lab.deleted_at.is_(None), Lab.is_demo.is_(False)).first()
    if lab is None:
        raise HTTPException(status_code=404, detail="Lab not found")
    lab_seat_service.set_lab_organization(db, lab, body.organization_id, current_user)
    db.commit()
    if lab.organization_id is None:
        return None
    org = db.get(Organization, lab.organization_id)
    db.refresh(org)
    return _out(org)
