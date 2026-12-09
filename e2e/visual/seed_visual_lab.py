"""Seed the lab the visual regression suite photographs.

Run from a backend directory (``cd backend && python ../e2e/visual/seed_visual_lab.py``)
with DATABASE_URL pointing at an empty, migrated database. It creates one lab
filled by the demo seeder (long IVD kit names, storage grids, orders in every
state, supplies, cocktails) one user per role, a second lab admin, and a
super admin with a few more labs, demo leads and a ticket to manage. run.sh seeds the base
build's database once and copies it for the PR build, so both builds show
identical data, timestamps included (the demo seeder
uses the clock and Python's per-process hash, so seeding twice would differ).
"""

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.models import DemoLead, Lab, SupportTicket, User, UserRole
from app.services.demo_service import seed_demo_lab

PASSWORD = "VisualPass123!"
USERS = [
    (UserRole.LAB_ADMIN, "Alex Admin"),
    (UserRole.SUPERVISOR, "Sam Supervisor"),
    (UserRole.TECH, "Taylor Tech"),
    (UserRole.READ_ONLY, "Riley Reader"),
]


def main() -> None:
    """Create the lab and its users, then commit."""
    db = SessionLocal()
    lab = Lab(
        name="Visual Lab",
        is_demo=True,
        billing_status="active",
        settings={
            "storage_enabled": True,
            "qc_doc_required": True,
            "cocktails_enabled": True,
            "setup_complete": True,
        },
    )
    db.add(lab)
    db.flush()
    users = {}
    for role, name in USERS:
        # A real-looking domain: the API rejects reserved ones such as .test.
        user = User(
            lab_id=lab.id,
            email=f"{role.value}@visuallab.io",
            hashed_password=hash_password(PASSWORD),
            full_name=name,
            role=role,
        )
        db.add(user)
        users[role] = user
    db.flush()
    seed_demo_lab(db, lab, users[UserRole.LAB_ADMIN])
    # A second lab admin, so roles.spec.ts can check what one admin is
    # offered on a fellow admin's row.
    db.add(User(
        lab_id=lab.id,
        email="admin2@visuallab.io",
        hashed_password=hash_password(PASSWORD),
        full_name="Avery Admin",
        role=UserRole.LAB_ADMIN,
    ))
    # seed_demo_lab only runs on demo labs; turn it into a normal lab after so
    # the demo-only restrictions don't change what the screens show.
    lab.is_demo = False
    seed_platform(db, users[UserRole.TECH])
    db.commit()
    db.close()


def seed_platform(db, tech: User) -> None:
    """Add what the super admin screens list: labs, demo leads, a ticket and fellow super admins.

    Long names and email addresses on purpose: they are what pushes a table
    wider than a phone.
    """
    db.add(User(
        lab_id=None,
        email="super_admin@visuallab.io",
        hashed_password=hash_password(PASSWORD),
        full_name="Sue Super",
        role=UserRole.SUPER_ADMIN,
    ))
    # A pending invite and a deactivated colleague, so the Super Admins screen shows
    # every status and button.
    for email, name, active in [
        ("bartholomew.pendingsworth-invite@labaid-operations.example.com", "Bartholomew Pendingsworth", True),
        ("former.colleague@labaid.example.com", "Dana Former", False),
    ]:
        db.add(User(
            lab_id=None,
            email=email,
            hashed_password=hash_password(PASSWORD),
            full_name=name,
            role=UserRole.SUPER_ADMIN,
            is_active=active,
            must_change_password=active,
        ))
    for name, status in [
        ("Massachusetts General Flow Cytometry Core Facility", "trial"),
        ("Brightwell Biotherapeutics Translational Immunology", "past_due"),
        ("Northshore Clinical Hematopathology Laboratory", "invoice_pending"),
        ("Old Harbor Research Institute", "cancelled"),
    ]:
        db.add(Lab(name=name, billing_status=status, settings={"setup_complete": True}))
    db.add(Lab(name="Demo Lab 1", is_demo=True, demo_status="available"))
    for i in range(3):
        db.add(DemoLead(
            email=f"principal.investigator.{i}@longuniversityname-example.edu",
            source="landing_page_hero",
            login_count=i,
        ))
    db.add(SupportTicket(
        lab_id=tech.lab_id,
        user_id=tech.id,
        subject="Scanner reads the expiry as the lot on Multitest 6-color TBNK kits",
        message="Scanning the outer box fills the lot field with the expiry date.",
    ))


if __name__ == "__main__":
    main()
