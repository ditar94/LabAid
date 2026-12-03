"""People who work in several labs: organizations, lab seats and switching.

A person's home ``User`` row holds their login. In each other lab of the
same organization they get an extra seat: a ``User`` row with that lab's
``lab_id`` and role, pointing at the home row through ``primary_user_id``.
Switching labs means issuing a session for the seat in that lab, so every
lab-scoped query keeps working on ``current_user.lab_id`` and a person can
only ever reach labs where they hold an active seat.
"""

import secrets
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.models import BillingStatus, Lab, Organization, User, UserRole
from app.services.audit import is_support, log_audit, snapshot_lab, snapshot_user


def home_user_id(user: User) -> UUID:
    """The id of the row that holds this person's login."""
    return user.primary_user_id or user.id


def find_login_user(db: Session, email: str) -> User | None:
    """The home row for an email address, which is the only row that can log in."""
    return db.query(User).filter(
        func.lower(User.email) == email.lower(),
        User.primary_user_id.is_(None),
    ).first()


def _seat_query(db: Session, user: User):
    """Active seats of this person in active, undeleted labs, home row included."""
    person = home_user_id(user)
    return (
        db.query(User, Lab)
        .join(Lab, Lab.id == User.lab_id)
        .filter(
            (User.id == person) | (User.primary_user_id == person),
            User.is_active.is_(True),
            Lab.is_active.is_(True),
            Lab.deleted_at.is_(None),
        )
    )


def _usable(db: Session, user: User, rows: list[tuple[User, Lab]]) -> list[tuple[User, Lab]]:
    """Drop extra seats whose lab no longer shares an organization with the home lab.

    A seat only makes sense inside one organization. If labs are regrouped
    after a seat was made, the seat stays on record but can't be entered.
    """
    home = db.get(User, home_user_id(user))
    home_org = db.query(Lab.organization_id).filter(Lab.id == home.lab_id).scalar() if home else None
    return [
        (seat, lab) for seat, lab in rows
        if seat.primary_user_id is None or (home_org is not None and lab.organization_id == home_org)
    ]


def list_seats(db: Session, user: User) -> list[tuple[User, Lab]]:
    """Every lab this person can switch to, sorted by lab name."""
    if user.lab_id is None or user.role == UserRole.SUPER_ADMIN:
        return []
    return _usable(db, user, _seat_query(db, user).order_by(Lab.name).all())


def seat_summaries(db: Session, user: User) -> list[dict]:
    """The labs to offer in the lab switcher, marking the one in use.

    Empty for super admins, including during support access.
    """
    return [
        {"lab_id": lab.id, "lab_name": lab.name, "role": seat.role, "is_current": seat.id == user.id}
        for seat, lab in list_seats(db, user)
    ]


def find_seat(db: Session, user: User, lab_id: UUID) -> tuple[User, Lab] | None:
    """This person's active seat in ``lab_id``, or None."""
    rows = _usable(db, user, _seat_query(db, user).filter(User.lab_id == lab_id).all())
    return rows[0] if rows else None


def labs_share_organization(db: Session, lab_a_id: UUID, lab_b_id: UUID) -> bool:
    """Whether two labs belong to the same organization."""
    orgs = dict(db.query(Lab.id, Lab.organization_id).filter(Lab.id.in_([lab_a_id, lab_b_id])).all())
    org_a, org_b = orgs.get(lab_a_id), orgs.get(lab_b_id)
    return org_a is not None and org_a == org_b


def add_seat(db: Session, *, home: User, lab_id: UUID, role: UserRole, actor: User) -> User:
    """Give a person from a sister lab a seat in ``lab_id`` with ``role``.

    Only labs in the same organization share people, so a lab admin can't
    pull in, or learn about, accounts from unrelated labs. Raises 400 when
    the person already has a seat here.
    """
    if home.lab_id == lab_id or db.query(User).filter(
        User.primary_user_id == home.id, User.lab_id == lab_id
    ).first():
        raise HTTPException(status_code=400, detail="This person already has an account in this lab")

    seat = User(
        lab_id=lab_id,
        primary_user_id=home.id,
        email=home.email,
        full_name=home.full_name,
        # Unusable: an extra seat signs in through the home row only.
        hashed_password=hash_password(secrets.token_urlsafe(32)),
        role=role,
        must_change_password=False,
    )
    db.add(seat)
    db.flush()
    log_audit(
        db,
        lab_id=lab_id,
        user_id=actor.id,
        action="user.seat_added",
        entity_type="user",
        entity_id=seat.id,
        after_state=snapshot_user(seat),
        note="Added from a sister lab in the same organization",
        is_support_action=is_support(actor),
    )
    return seat


def check_seat_reactivation(db: Session, seat: User) -> None:
    """Refuse to reactivate a seat whose home lab has left this lab's organization."""
    home = db.get(User, seat.primary_user_id)
    if home is None or home.lab_id is None or not labs_share_organization(db, home.lab_id, seat.lab_id):
        raise HTTPException(
            status_code=400,
            detail="This person's home lab is no longer in your organization, so they can't be reactivated here.",
        )


def sync_seat_emails(db: Session, home: User, actor: User) -> None:
    """Copy a home row's new email to the person's extra seats, so lab notices reach them."""
    for seat in db.query(User).filter(User.primary_user_id == home.id, User.email != home.email):
        before = snapshot_user(seat)
        seat.email = home.email
        log_audit(
            db,
            lab_id=seat.lab_id,
            user_id=actor.id,
            action="user.updated",
            entity_type="user",
            entity_id=seat.id,
            before_state=before,
            after_state=snapshot_user(seat),
            note="Email updated in their home lab",
            is_support_action=is_support(actor),
        )


# ── Organizations (super admin) ──────────────────────────────────────────────


def create_organization(db: Session, name: str) -> Organization:
    """Create an empty organization. Raises 400 if the name is taken.

    Not audited by itself: audit entries belong to a lab, so each lab that
    joins records a ``lab.organization_changed`` entry instead.
    """
    name = name.strip()
    if db.query(Organization).filter(func.lower(Organization.name) == name.lower()).first():
        raise HTTPException(status_code=400, detail="An organization with this name already exists")
    org = Organization(name=name)
    db.add(org)
    db.flush()
    return org


def set_lab_organization(db: Session, lab: Lab, organization_id: UUID | None, actor: User) -> Lab:
    """Move a lab into an organization, or out of one with ``None``.

    A lab whose people hold seats in sister labs, or that hosts seats of
    people from them, can't leave its organization: those seats only make
    sense inside one organization. Remove the seats first.
    """
    if organization_id is not None and db.get(Organization, organization_id) is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    if lab.organization_id == organization_id:
        return lab
    if lab.organization_id is not None and _lab_has_shared_people(db, lab.id):
        raise HTTPException(
            status_code=400,
            detail="People in this lab also have accounts in sister labs. Deactivate those accounts first.",
        )

    before = snapshot_lab(lab)
    lab.organization_id = organization_id
    log_audit(
        db,
        lab_id=lab.id,
        user_id=actor.id,
        action="lab.organization_changed",
        entity_type="lab",
        entity_id=lab.id,
        before_state=before,
        after_state=snapshot_lab(lab),
        is_support_action=True,
    )
    return lab


def _lab_has_shared_people(db: Session, lab_id: UUID) -> bool:
    """Whether any active seat links this lab with another lab."""
    hosted = db.query(User.id).filter(
        User.lab_id == lab_id, User.primary_user_id.isnot(None), User.is_active.is_(True)
    ).first()
    home_ids = db.query(User.id).filter(User.lab_id == lab_id)
    lent = db.query(User.id).filter(
        User.primary_user_id.in_(home_ids), User.is_active.is_(True)
    ).first()
    return hosted is not None or lent is not None


# ── Sister sites (lab admin self-service) ────────────────────────────────────

# Lab habits a new site starts with, copied from the lab that adds it. Sign-in,
# billing and setup state are left out: the new site sets those up itself.
_INHERITED_SETTINGS = (
    "sealed_counts_only", "expiry_warn_days", "qc_doc_required", "storage_enabled",
    "cocktails_enabled", "supplies_enabled", "order_approval_required", "flag_low_stock",
    "daily_alert_email", "monthly_spend_email",
)


def _organization_for(db: Session, lab: Lab, actor: User) -> Organization:
    """The lab's organization, creating one named after the lab if it has none."""
    if lab.organization_id is not None:
        return db.get(Organization, lab.organization_id)
    name, n = lab.name, 1
    while db.query(Organization.id).filter(func.lower(Organization.name) == name.lower()).first():
        n += 1
        name = f"{lab.name} ({n})"
    org = Organization(name=name)
    db.add(org)
    db.flush()
    before = snapshot_lab(lab)
    lab.organization_id = org.id
    log_audit(
        db,
        lab_id=lab.id,
        user_id=actor.id,
        action="lab.organization_changed",
        entity_type="lab",
        entity_id=lab.id,
        before_state=before,
        after_state=snapshot_lab(lab),
        note="Organization created to add a sister site",
        is_support_action=is_support(actor),
    )
    return org


# A paying lab covers itself plus this many sites; bigger networks get an
# Enterprise quote (Denny, Dec 3 2026).
MAX_BILLED_SITES = 2

_PAYING_STATUSES = (
    BillingStatus.TRIAL.value, BillingStatus.ACTIVE.value, BillingStatus.INVOICE_PENDING.value,
)


def paying_lab(db: Session, lab: Lab) -> Lab:
    """The lab whose subscription pays for ``lab``: itself, or the lab it was added from."""
    if lab.billed_with_lab_id:
        payer = db.get(Lab, lab.billed_with_lab_id)
        if payer is not None:
            return payer
    return lab


def billed_site_count(db: Session, payer: Lab) -> int:
    """How many sister sites the lab's subscription pays for."""
    return db.query(Lab).filter(Lab.billed_with_lab_id == payer.id, Lab.deleted_at.is_(None)).count()


def refuse_deleting_a_paying_lab(db: Session, lab: Lab) -> None:
    """Stop a lab that pays for sister sites from being deleted.

    Its subscription is the one the sites run on, so deleting it would lock
    every site. The sites are removed or moved first.
    """
    if billed_site_count(db, lab) > 0:
        raise HTTPException(
            status_code=409,
            detail="This lab pays for other sites. Remove or move your other sites first.",
        )


def sync_sites_plan_tier(db: Session, payer: Lab, actor_id: UUID | None) -> None:
    """Give the paying lab's sites its plan, so plan checks inside a site match what is paid for.

    A site moving to Enterprise gets single sign-on switched on, as the paying lab does.
    """
    from app.services.sso_service import include_sso_with_enterprise

    sites = db.query(Lab).filter(Lab.billed_with_lab_id == payer.id, Lab.deleted_at.is_(None))
    for site in sites:
        if site.plan_tier != payer.plan_tier:
            site.plan_tier = payer.plan_tier
            include_sso_with_enterprise(db, site, actor_id)


def add_sister_lab(db: Session, current_lab: Lab, name: str, actor: User) -> Lab:
    """Create a new site in the same organization, with ``actor`` as its lab admin.

    A lab admin can open another location without contacting support. The
    lab joins an organization (one is created if needed) so the admin can use
    the lab switcher, and the new site starts with this lab's settings. The
    site is billed on the paying lab's subscription and follows its billing
    status; past ``MAX_BILLED_SITES`` the lab is pointed to an Enterprise quote.
    The caller syncs the subscription after committing.
    """
    from app.models.models import AuthProviderType, LabAuthProvider
    from app.services.lab_service import ensure_lab_name_free
    from app.services.storage import create_temporary_storage

    name = name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Site name is required")
    if current_lab.is_demo:
        raise HTTPException(status_code=403, detail="Demo labs can't add sites")
    payer = paying_lab(db, current_lab)
    if payer.billing_status not in _PAYING_STATUSES:
        raise HTTPException(status_code=409, detail="Renew your subscription before adding a site.")
    if billed_site_count(db, payer) >= MAX_BILLED_SITES:
        raise HTTPException(
            status_code=409,
            detail="Your plan covers up to 3 sites. Contact us for an Enterprise quote to add more.",
        )
    ensure_lab_name_free(db, name)

    org = _organization_for(db, current_lab, actor)
    source = current_lab.settings or {}
    site = Lab(
        name=name,
        organization_id=org.id,
        billed_with_lab_id=payer.id,
        billing_status=payer.billing_status,
        plan_tier=payer.plan_tier,
        settings={key: source[key] for key in _INHERITED_SETTINGS if key in source},
    )
    db.add(site)
    db.flush()
    create_temporary_storage(db, site.id)
    db.add(LabAuthProvider(lab_id=site.id, provider_type=AuthProviderType.PASSWORD, config={}, is_enabled=True))

    log_audit(
        db,
        lab_id=site.id,
        user_id=actor.id,
        action="lab.created",
        entity_type="lab",
        entity_id=site.id,
        after_state=snapshot_lab(site),
        note=f"Added as a sister site of {current_lab.name}, billed with {payer.name}",
        is_support_action=is_support(actor),
    )
    log_audit(
        db,
        lab_id=current_lab.id,
        user_id=actor.id,
        action="lab.site_added",
        entity_type="lab",
        entity_id=site.id,
        after_state=snapshot_lab(site),
        is_support_action=is_support(actor),
    )
    from app.services.sso_service import include_sso_with_enterprise

    include_sso_with_enterprise(db, site, actor.id)
    home = db.get(User, home_user_id(actor))
    add_seat(db, home=home, lab_id=site.id, role=UserRole.LAB_ADMIN, actor=actor)
    return site
