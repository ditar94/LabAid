"""Single sign-on rules above the OIDC protocol itself.

``oidc_service`` talks to Microsoft and Google. This module decides who gets
SSO (it comes with the Enterprise plan) and which LabAid account an SSO login
opens when one person works in several sister labs.
"""

from uuid import UUID

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.models.models import AuthProviderType, Lab, LabAuthProvider, User
from app.services.audit import log_audit, snapshot_lab
from app.services.lab_seat_service import find_seat, seat_summaries


def include_sso_with_enterprise(db: Session, lab: Lab, actor_id: UUID | None) -> None:
    """Switch SSO on for a lab that is on Enterprise, so the lab admin can set it up.

    SSO is an Enterprise feature, so a lab that upgrades shouldn't have to ask
    support to turn it on. Leaving Enterprise doesn't switch it off here:
    that would stop SSO-only labs from signing in, so a super admin decides.
    """
    if lab.plan_tier != "enterprise" or (lab.settings or {}).get("sso_enabled"):
        return
    before = snapshot_lab(lab)
    lab.settings = {**(lab.settings or {}), "sso_enabled": True}
    flag_modified(lab, "settings")
    if actor_id is not None:
        log_audit(
            db,
            lab_id=lab.id,
            user_id=actor_id,
            action="lab.settings_updated",
            entity_type="lab",
            entity_id=lab.id,
            before_state=before,
            after_state=snapshot_lab(lab),
            note="Single sign-on included with Enterprise",
        )


def account_in_lab(db: Session, user: User, lab_id: UUID) -> User | None:
    """The person's own account in ``lab_id``: their home row or their seat there.

    An SSO login belongs to the lab whose provider verified it, so a person who
    works in several sister labs lands in that lab, not always in their home lab.
    """
    if user.lab_id == lab_id:
        return user
    found = find_seat(db, user, lab_id)
    return found[0] if found else None


def required_sso_provider(db: Session, lab_id: UUID) -> str | None:
    """The SSO provider type a person must use to enter this lab, or None if a password session may.

    Only set when the lab has turned password login off, so the lab switcher
    knows to send the person through the lab's identity provider instead.
    """
    providers = db.query(LabAuthProvider).filter(
        LabAuthProvider.lab_id == lab_id, LabAuthProvider.is_enabled.is_(True)
    ).order_by(LabAuthProvider.created_at).all()
    password_off = db.query(LabAuthProvider.id).filter(
        LabAuthProvider.lab_id == lab_id,
        LabAuthProvider.provider_type == AuthProviderType.PASSWORD,
        LabAuthProvider.is_enabled.is_(False),
    ).first()
    lab = db.get(Lab, lab_id)
    if not password_off or not lab or not (lab.settings or {}).get("sso_enabled"):
        return None
    sso = [p for p in providers if p.provider_type in (AuthProviderType.OIDC_MICROSOFT, AuthProviderType.OIDC_GOOGLE)]
    return sso[0].provider_type.value if sso else None


def lab_switcher_entries(db: Session, user: User) -> list[dict]:
    """The lab switcher's labs, each marked with the SSO provider it requires, if any."""
    return [
        {**seat, "sso_provider": None if seat["is_current"] else required_sso_provider(db, seat["lab_id"])}
        for seat in seat_summaries(db, user)
    ]
