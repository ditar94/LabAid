"""One call the frontend makes after sign-in to load the user, lab settings and lab switcher."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session
from datetime import datetime, timedelta, timezone

from app.core.database import get_db
from app.middleware.auth import get_current_user
from app.routers.auth_providers import password_enabled as _password_enabled
from app.services import lab_seat_service
from app.services.sso_service import lab_switcher_entries
from app.models.models import DemoLead, Fluorochrome, Lab, StorageUnit, User, UserRole
from app.schemas.schemas import (
    FluorochromeOut,
    Lab as LabSchema,
    LabSeatOut,
    StorageUnitOut,
    UserOut,
)

router = APIRouter(prefix="/api", tags=["bootstrap"])


class BootstrapResponse(BaseModel):
    """Everything the app shell needs after sign-in, in one response.

    ``labs`` is filled only for a super admin who isn't impersonating (for the lab picker);
    ``lab_settings`` carries the paying lab's billing state for sister sites.
    """
    user: UserOut
    lab_settings: dict
    lab_name: str | None = None
    fluorochromes: list[FluorochromeOut]
    storage_units: list[StorageUnitOut]
    labs: list[LabSchema] | None = None
    # Labs this person can switch between; one entry for most people.
    my_labs: list[LabSeatOut] = []


@router.get("/bootstrap", response_model=BootstrapResponse)
def bootstrap(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Single call that returns everything needed to render the app shell.
    Replaces GET /auth/me + GET /labs/my-settings + GET /fluorochromes/ +
    GET /storage/units + GET /labs/ (super admin).
    """
    # 1. Lab settings
    lab_settings: dict = {}
    lab: Lab | None = None
    if current_user.lab_id:
        lab = db.query(Lab).filter(Lab.id == current_user.lab_id).first()
        if lab:
            # A sister site shows the billing state of the lab that pays for it.
            payer = lab_seat_service.paying_lab(db, lab)
            lab_settings = {
                **(lab.settings or {}),
                "billing_status": payer.billing_status,
                "is_active": lab.is_active and payer.is_active,
                "trial_ends_at": payer.trial_ends_at.isoformat() if payer.trial_ends_at else None,
                "is_demo": lab.is_demo,
                "cancellation_reason": payer.cancellation_reason,
                "plan_tier": payer.plan_tier or "standard",
                "billed_with_lab_name": payer.name if payer.id != lab.id else None,
            }

    if current_user.lab_id:
        lab_settings["password_enabled"] = _password_enabled(db, current_user.lab_id)

    # 2. Fluorochromes
    storage_disabled = lab_settings.get("storage_enabled") is False
    fluorochromes = []
    if current_user.lab_id:
        fluorochromes = (
            db.query(Fluorochrome)
            .filter(Fluorochrome.lab_id == current_user.lab_id)
            .all()
        )

    # 3. Storage units
    storage_units = []
    if current_user.lab_id and not storage_disabled:
        storage_units = (
            db.query(StorageUnit)
            .filter(
                StorageUnit.lab_id == current_user.lab_id,
                StorageUnit.is_active.is_(True),
            )
            .all()
        )

    # 4. Track demo user session (login_count / last_login_at)
    if lab and lab.is_demo:
        now = datetime.now(timezone.utc)
        lead = (
            db.query(DemoLead)
            .filter(
                DemoLead.demo_lab_id == lab.id,
                DemoLead.status.in_(["notified", "active"]),
            )
            .first()
        )
        if lead:
            stale = not lead.last_login_at or lead.last_login_at < now - timedelta(minutes=30)
            if stale:
                lead.login_count = (lead.login_count or 0) + 1
                lead.last_login_at = now
                lead.status = "active"
                db.commit()

    # 5. Labs list (super admin only, not impersonating)
    labs = None
    is_impersonating = getattr(current_user, "_is_impersonating", False)
    if current_user.role == UserRole.SUPER_ADMIN and not is_impersonating:
        labs = db.query(Lab).filter(Lab.is_demo.is_(False)).order_by(Lab.name).all()

    return BootstrapResponse(
        user=UserOut.model_validate(current_user),
        lab_settings=lab_settings,
        lab_name=lab.name if lab else None,
        fluorochromes=fluorochromes,
        storage_units=storage_units,
        labs=labs,
        my_labs=lab_switcher_entries(db, current_user),
    )
