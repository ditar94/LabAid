"""Organizations: groups of labs that share people (super admin setup)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.middleware.auth import require_role
from app.models.models import Lab, Organization, User, UserRole
from app.schemas.schemas import LabOrganizationUpdate, OrganizationCreate, OrganizationOut
from app.services import lab_seat_service

router = APIRouter(prefix="/api/organizations", tags=["organizations"])


def _out(org: Organization) -> OrganizationOut:
    return OrganizationOut(
        id=org.id,
        name=org.name,
        lab_ids=[lab.id for lab in org.labs if lab.deleted_at is None],
    )


@router.get("/", response_model=list[OrganizationOut])
def list_organizations(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
    return [_out(org) for org in db.query(Organization).order_by(Organization.name)]


@router.post("/", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED)
def create_organization(
    body: OrganizationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(UserRole.SUPER_ADMIN)),
):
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
