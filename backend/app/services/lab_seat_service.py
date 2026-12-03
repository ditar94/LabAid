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
from app.models.models import Lab, Organization, User, UserRole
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
