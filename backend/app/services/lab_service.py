"""Changes a lab admin makes to the lab itself, such as its name."""

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import Lab, User
from app.services.audit import log_audit, snapshot_lab


def rename_lab(db: Session, lab: Lab, new_name: str, actor: User) -> Lab:
    """Give a lab a new name, keeping lab names unique regardless of case.

    Demo labs are refused: they are handed from one visitor to the next, so a
    new name would carry over to strangers.
    """
    name = new_name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Lab name is required")
    if lab.is_demo:
        raise HTTPException(status_code=403, detail="Demo labs can't be renamed")
    if name == lab.name:
        return lab
    taken = db.query(Lab.id).filter(func.lower(Lab.name) == name.lower(), Lab.id != lab.id).first()
    if taken:
        raise HTTPException(status_code=409, detail="A lab with this name already exists")

    before = snapshot_lab(lab)
    lab.name = name
    log_audit(
        db,
        lab_id=lab.id,
        user_id=actor.id,
        action="lab.renamed",
        entity_type="lab",
        entity_id=lab.id,
        before_state=before,
        after_state=snapshot_lab(lab),
    )
    return lab
