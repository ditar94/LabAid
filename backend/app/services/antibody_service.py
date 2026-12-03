"""Creating antibodies (reagents), shared by the Inventory page and order requests."""

from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import Antibody, Fluorochrome, ReagentComponent, User
from app.schemas.schemas import AntibodyCreate
from app.services.audit import is_support, log_audit, snapshot_antibody
from app.services.barcode_parser import normalize_for_matching, normalize_target
from app.services.fluorochrome_catalog import normalize_fluorochrome
from app.services.stock_levels import check_max_stock
from app.services.vendor_catalog_names import normalize_vendor

DEFAULT_FLUORO_COLOR = "#9ca3af"


def create_antibody(db: Session, lab_id: UUID, user: User, body: AntibodyCreate, note: str | None = None) -> Antibody:
    """Add an antibody to a lab's inventory, audited as antibody.created. The caller commits.

    Target, fluorochrome and vendor are stored in their canonical spelling,
    with normalized copies for matching across labs, and a fluorochrome the
    lab doesn't have yet is added to its list.
    """
    check_max_stock(body.low_stock_threshold, body.max_stock)
    target_display = normalize_target(body.target)
    fluoro_display = normalize_fluorochrome(body.fluorochrome)
    vendor_display = normalize_vendor(body.vendor)

    if fluoro_display:
        existing_fluoro = (
            db.query(Fluorochrome)
            .filter(Fluorochrome.lab_id == lab_id)
            .filter(func.lower(Fluorochrome.name) == func.lower(fluoro_display))
            .first()
        )
        if not existing_fluoro:
            db.add(Fluorochrome(lab_id=lab_id, name=fluoro_display, color=DEFAULT_FLUORO_COLOR))

    ab_data = body.model_dump(exclude={"target", "fluorochrome", "vendor", "components"})
    ab = Antibody(
        lab_id=lab_id,
        **ab_data,
        target=target_display,
        fluorochrome=fluoro_display,
        vendor=vendor_display,
        target_normalized=normalize_for_matching(target_display),
        fluorochrome_normalized=normalize_for_matching(fluoro_display),
        name_normalized=normalize_for_matching(body.name),
    )
    db.add(ab)
    db.flush()

    for comp in body.components or []:
        db.add(ReagentComponent(
            antibody_id=ab.id,
            target=comp.target,
            fluorochrome=comp.fluorochrome,
            clone=comp.clone,
            ordinal=comp.ordinal,
        ))
    db.flush()

    log_audit(
        db,
        lab_id=lab_id,
        user_id=user.id,
        action="antibody.created",
        entity_type="antibody",
        entity_id=ab.id,
        after_state=snapshot_antibody(ab),
        note=note,
        is_support_action=is_support(user),
    )
    return ab
