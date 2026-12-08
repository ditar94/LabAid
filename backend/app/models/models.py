"""SQLAlchemy models for every table. Lab-owned rows carry lab_id for tenant scoping."""

import enum
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.core.database import Base


# ── Enums ──────────────────────────────────────────────────────────────────


class UserRole(str, enum.Enum):
    """A person's role in a lab, from most to least access. Super admin is LabAid staff, not a lab member."""
    SUPER_ADMIN = "super_admin"
    LAB_ADMIN = "lab_admin"
    SUPERVISOR = "supervisor"
    TECH = "tech"
    READ_ONLY = "read_only"


class QCStatus(str, enum.Enum):
    """Where a lot (or cocktail lot) stands on its QC check. Only approved lots count as usable stock."""
    PENDING = "pending"
    APPROVED = "approved"
    FAILED = "failed"


class VialStatus(str, enum.Enum):
    """A vial's lifecycle: sealed, then opened, then used up. Nothing sets ``ARCHIVED`` today."""
    SEALED = "sealed"
    OPENED = "opened"
    DEPLETED = "depleted"
    ARCHIVED = "archived"


class TicketStatus(str, enum.Enum):
    """Where a support ticket stands, from first message to closed."""
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class LotRequestStatus(str, enum.Enum):
    """Where a tech's request to add an unknown reagent lot stands; a supervisor approves or rejects it."""
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class ReagentOrderStatus(str, enum.Enum):
    """An order's progress from request through approval and purchase to delivery, or its
    end by rejection or cancellation.
    """
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    ORDERED = "ordered"
    BACKORDERED = "backordered"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class Designation(str, enum.Enum):
    """The reagent's regulatory label: IVD (cleared for diagnostic use), RUO (research use
    only) or ASR (analyte-specific reagent).
    """
    IVD = "ivd"
    RUO = "ruo"
    ASR = "asr"


class BillingStatus(str, enum.Enum):
    """Where the lab stands with LabAid billing. Invoice pending means an invoice was sent
    and isn't paid yet.
    """
    TRIAL = "trial"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"
    INVOICE_PENDING = "invoice_pending"


class AuthProviderType(str, enum.Enum):
    """How a lab's people can sign in.

    SAML settings can be saved, but only password, Microsoft and Google sign-in work today.
    """
    PASSWORD = "password"
    OIDC_MICROSOFT = "oidc_microsoft"
    OIDC_GOOGLE = "oidc_google"
    SAML = "saml"


class CocktailLotStatus(str, enum.Enum):
    """A mixed cocktail batch's lifecycle: in use, used up, or archived."""
    ACTIVE = "active"
    DEPLETED = "depleted"
    ARCHIVED = "archived"


# ── Models ─────────────────────────────────────────────────────────────────


class Organization(Base):
    """A group of labs run by one company, such as a network of sites.

    Labs in the same organization can share people: a lab admin can add
    someone from a sister lab without a second login (see ``User``), and
    managers who belong to several of the labs get a combined view.
    """
    __tablename__ = "organizations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(200), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    labs = relationship("Lab", back_populates="organization")


class Lab(Base):
    """A customer lab (tenant): its billing state from Stripe, settings and demo fields.

    A sister site points billed_with_lab_id at the lab that pays for it.
    """
    __tablename__ = "labs"
    __table_args__ = (
        Index('ix_labs_demo_available', 'is_demo', postgresql_where=text("is_demo = true AND demo_status = 'available'")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(200), nullable=False, unique=True)
    organization_id = Column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True, index=True)
    # A sister site added by a lab admin is paid for on this lab's subscription
    # and follows its billing status.
    billed_with_lab_id = Column(
        UUID(as_uuid=True), ForeignKey("labs.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    is_active = Column(Boolean, default=True, nullable=False)
    # Set by a super admin. Keeps the lab read-only whatever its billing says,
    # so Stripe updates can't undo the suspension.
    suspended_by_admin = Column(Boolean, nullable=False, default=False, server_default="false")
    billing_status = Column(String(20), nullable=False, server_default="trial", default="trial")
    billing_updated_at = Column(DateTime(timezone=True), nullable=True)
    trial_ends_at = Column(DateTime(timezone=True), nullable=True)
    stripe_customer_id = Column(String(255), nullable=True, unique=True)
    stripe_subscription_id = Column(String(255), nullable=True)
    billing_email = Column(String(255), nullable=True)
    current_period_end = Column(DateTime(timezone=True), nullable=True)
    cancel_at_period_end = Column(Boolean, nullable=False, default=False, server_default="false")
    cancellation_reason = Column(String(50), nullable=True)
    plan_tier = Column(String(20), nullable=False, server_default="standard", default="standard")
    settings = Column(JSON, nullable=False, server_default="{}")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    deletion_requested_at = Column(DateTime(timezone=True), nullable=True)

    is_demo = Column(Boolean, nullable=False, default=False, server_default="false")
    demo_status = Column(String(20), nullable=True)
    demo_assigned_email = Column(String(255), nullable=True)
    demo_expires_at = Column(DateTime(timezone=True), nullable=True)
    demo_assigned_at = Column(DateTime(timezone=True), nullable=True)
    demo_reset_at = Column(DateTime(timezone=True), nullable=True)
    demo_cycle_count = Column(Integer, nullable=False, default=0, server_default="0")

    organization = relationship("Organization", back_populates="labs")
    users = relationship("User", back_populates="lab")
    antibodies = relationship("Antibody", back_populates="lab")
    storage_units = relationship("StorageUnit", back_populates="lab")
    fluorochromes = relationship("Fluorochrome", back_populates="lab")
    cocktail_recipes = relationship("CocktailRecipe", back_populates="lab")
    auth_providers = relationship("LabAuthProvider", back_populates="lab")


class Fluorochrome(Base):
    """A dye the lab uses, with the color it is shown in across the app. Each lab keeps its own list."""
    __tablename__ = "fluorochromes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    name = Column(String(100), nullable=False)
    color = Column(String(7), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, server_default="true")

    lab = relationship("Lab", back_populates="fluorochromes")


class User(Base):
    """A person's seat in one lab, with that lab's role.

    Most people have a single row. Someone who works in several labs of one
    organization has a home row, which holds their login (email, password,
    lockout, invite tokens), plus one extra seat per other lab that points at
    it through ``primary_user_id``. An extra seat never logs in by itself; the
    person signs in with the home row and switches labs. Keeping one row per
    lab means every lab-scoped query, role check and audit entry keeps working
    on ``lab_id`` alone.
    """
    __tablename__ = "users"
    __table_args__ = (
        # Login emails are unique; extra seats repeat their home row's email.
        Index(
            "uq_users_login_email", "email", unique=True,
            postgresql_where=text("primary_user_id IS NULL"),
            sqlite_where=text("primary_user_id IS NULL"),
        ),
        UniqueConstraint("primary_user_id", "lab_id", name="uq_users_primary_lab"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=True, index=True)
    primary_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True)
    email = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(200), nullable=False)
    role = Column(Enum(UserRole, values_callable=lambda e: [x.value for x in e]), nullable=False, default=UserRole.TECH)
    is_active = Column(Boolean, default=True, nullable=False)
    must_change_password = Column(Boolean, default=False, nullable=False)
    invite_token = Column(String(64), nullable=True, unique=True, index=True)
    invite_token_expires_at = Column(DateTime(timezone=True), nullable=True)
    failed_login_attempts = Column(Integer, default=0, nullable=False, server_default="0")
    locked_until = Column(DateTime(timezone=True), nullable=True)
    # Sessions signed in before this moment stop working. Set on the home row
    # when the password changes or is reset, so a stolen session can't outlast it.
    sessions_revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lab = relationship("Lab", back_populates="users")
    primary_user = relationship("User", remote_side=[id])
    external_identities = relationship("ExternalIdentity", back_populates="user")


class RevokedSession(Base):
    """A signed-out session. Its token is refused until it would have expired.

    Tokens are stateless, so signing out records the session id here; rows
    past ``expires_at`` are pruned as new ones are added.
    """
    __tablename__ = "revoked_sessions"

    sid = Column(String(64), primary_key=True)
    expires_at = Column(DateTime(timezone=True), nullable=False, index=True)


class LabAuthProvider(Base):
    """One sign-in method a lab has set up (at most one of each type).

    ``config`` holds the SSO client settings, with the client secret encrypted.
    ``email_domain`` decides which people see the SSO button.
    """
    __tablename__ = "lab_auth_providers"
    __table_args__ = (
        UniqueConstraint("lab_id", "provider_type", name="uq_lab_auth_provider_type"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    provider_type = Column(
        Enum(AuthProviderType, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
    )
    config = Column(JSON, nullable=False, server_default="{}")
    email_domain = Column(String(255), nullable=True)
    is_enabled = Column(Boolean, default=True, nullable=False, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lab = relationship("Lab", back_populates="auth_providers")


class ExternalIdentity(Base):
    """Links a LabAid user to their account at Microsoft or Google, by the provider's stable
    subject id rather than the email, which can change.
    """
    __tablename__ = "external_identities"
    __table_args__ = (
        UniqueConstraint("provider_type", "provider_subject", name="uq_external_identity_provider_subject"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True)
    provider_type = Column(String(50), nullable=False)
    provider_subject = Column(String(255), nullable=False)
    provider_email = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="external_identities")


class Antibody(Base):
    """A reagent the lab stocks: an antibody, or an IVD kit with several components.

    Holds the stock rules that drive alerts and order requests: the low-stock and
    QC-approved low-stock levels, how many vials to request, and the overstock limit. The
    ``*_normalized`` columns let the same reagent be matched across labs despite spelling
    differences.
    """
    __tablename__ = "antibodies"
    __table_args__ = (
        Index('idx_antibody_normalized', 'lab_id', 'target_normalized', 'fluorochrome_normalized'),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    target = Column(String(100), nullable=True)  # e.g., CD3, CD4, CD45
    fluorochrome = Column(String(100), nullable=True)  # e.g., FITC, PE, APC
    clone = Column(String(100))
    vendor = Column(String(200))
    catalog_number = Column(String(100))
    designation = Column(
        Enum(Designation, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=Designation.RUO, server_default="ruo",
    )
    name = Column(String(300), nullable=True)  # IVD product name
    short_code = Column(String(10), nullable=True)  # abbreviation for grid cells
    color = Column(String(7), nullable=True)  # hex color for IVD grid tinting
    stability_days = Column(Integer, nullable=True)  # secondary expiration after opening
    low_stock_threshold = Column(Integer, nullable=True)
    approved_low_threshold = Column(Integer, nullable=True)
    reorder_quantity = Column(Integer, nullable=True)  # vials per automatic order request
    max_stock = Column(Integer, nullable=True)  # usable sealed vials above this are overstock
    overstock_alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Normalized columns for cross-lab matching (UPPERCASE, stripped of spaces/hyphens)
    target_normalized = Column(String(100), nullable=True)
    fluorochrome_normalized = Column(String(100), nullable=True)
    name_normalized = Column(String(255), nullable=True)

    lab = relationship("Lab", back_populates="antibodies")
    lots = relationship("Lot", back_populates="antibody")
    components = relationship("ReagentComponent", back_populates="antibody", cascade="all, delete-orphan", order_by="ReagentComponent.ordinal")


class ReagentComponent(Base):
    """One target and dye inside a multi-color IVD kit, in the order the kit lists them."""
    __tablename__ = "reagent_components"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    antibody_id = Column(UUID(as_uuid=True), ForeignKey("antibodies.id", ondelete="CASCADE"), nullable=False, index=True)
    target = Column(String(100), nullable=False)
    fluorochrome = Column(String(100), nullable=False)
    clone = Column(String(100), nullable=True)
    ordinal = Column(Integer, nullable=False, default=0)

    antibody = relationship("Antibody", back_populates="components")


class Lot(Base):
    """One manufacturer lot of a reagent, with its expiry and QC status. Its vials are the
    physical stock.

    ``vendor_barcode`` is what a scan matches against. The alert timestamps stop the daily
    email from reporting the same lot twice.
    """
    __tablename__ = "lots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    antibody_id = Column(
        UUID(as_uuid=True), ForeignKey("antibodies.id"), nullable=False, index=True
    )
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    lot_number = Column(String(100), nullable=False)
    vendor_barcode = Column(String(255), index=True)  # what the scanner reads
    gs1_ai = Column(JSON, nullable=True)  # parsed GS1 Application Identifiers
    expiration_date = Column(Date)
    qc_status = Column(Enum(QCStatus, values_callable=lambda e: [x.value for x in e]), nullable=False, default=QCStatus.PENDING)
    qc_approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    qc_approved_at = Column(DateTime(timezone=True), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, server_default="false")
    archive_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # When the daily alert digest last reported this lot, so each lot is listed once.
    expiry_alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    qc_alert_sent_at = Column(DateTime(timezone=True), nullable=True)

    antibody = relationship("Antibody", back_populates="lots")
    vials = relationship("Vial", back_populates="lot")
    qc_approver = relationship("User", foreign_keys=[qc_approved_by])
    documents = relationship("LotDocument", back_populates="lot")


class LotDocument(Base):
    """A file attached to a lot, such as a QC record or certificate of analysis.

    Deleting only marks it deleted, so QC history stays. ``storage_class`` follows whether
    the lab is active, so files of a cancelled lab move to cheaper archive storage.
    """
    __tablename__ = "lot_documents"
    __table_args__ = (
        Index('ix_lot_documents_lot_id_not_deleted', 'lot_id', postgresql_where=text("is_deleted = false")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id"), nullable=False, index=True)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_size = Column(BigInteger, nullable=True)  # bytes
    content_type = Column(String(100), nullable=True)
    checksum_sha256 = Column(String(64), nullable=True)
    description = Column(String(500), nullable=True)
    is_qc_document = Column(Boolean, default=False, nullable=False, server_default="false")
    storage_class = Column(String(20), nullable=True, server_default="hot")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    is_deleted = Column(Boolean, default=False, nullable=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    deleted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    lot = relationship("Lot", back_populates="documents")
    user = relationship("User", foreign_keys=[user_id])


class Vial(Base):
    """One physical tube from a lot, and where it sits in storage.

    A sealed vial holds one storage cell (enforced by a unique index); opening it frees the
    cell. ``open_expiration`` is the earlier expiry that starts when the vial is opened.
    """
    __tablename__ = "vials"
    __table_args__ = (
        Index('ix_vials_location_cell_unique', 'location_cell_id', unique=True, postgresql_where=text("location_cell_id IS NOT NULL")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id"), nullable=False, index=True)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    status = Column(Enum(VialStatus, values_callable=lambda e: [x.value for x in e]), nullable=False, default=VialStatus.SEALED, index=True)
    location_cell_id = Column(
        UUID(as_uuid=True), ForeignKey("storage_cells.id"), nullable=True
    )
    received_at = Column(DateTime(timezone=True), server_default=func.now())
    opened_at = Column(DateTime(timezone=True), nullable=True)
    opened_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    open_expiration = Column(Date, nullable=True)  # stability-based expiration
    depleted_at = Column(DateTime(timezone=True), nullable=True)
    depleted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    opened_for_qc = Column(Boolean, default=False, nullable=False, server_default="false")

    lot = relationship("Lot", back_populates="vials")
    location_cell = relationship("StorageCell", back_populates="vial")
    opener = relationship("User", foreign_keys=[opened_by])
    depleter = relationship("User", foreign_keys=[depleted_by])


class StorageUnit(Base):
    """A box or rack with a grid of cells where vials are kept.

    Each lab has one temporary unit that holds vials not yet placed in a real box.
    """
    __tablename__ = "storage_units"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    name = Column(String(200), nullable=False)  # e.g., "Freezer Box A1"
    rows = Column(Integer, nullable=False)
    cols = Column(Integer, nullable=False)
    temperature = Column(String(50))  # e.g., "-20°C", "4°C"
    is_active = Column(Boolean, default=True, nullable=False)
    is_temporary = Column(Boolean, default=False, nullable=False, server_default="false")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lab = relationship("Lab", back_populates="storage_units")
    cells = relationship(
        "StorageCell", back_populates="storage_unit", cascade="all, delete-orphan"
    )


class StorageCell(Base):
    """One position in a storage grid, holding at most one vial or cocktail lot."""
    __tablename__ = "storage_cells"
    __table_args__ = (
        Index('ix_storage_cells_unit_id', 'storage_unit_id'),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    storage_unit_id = Column(
        UUID(as_uuid=True), ForeignKey("storage_units.id"), nullable=False
    )
    row = Column(Integer, nullable=False)  # 0-indexed
    col = Column(Integer, nullable=False)  # 0-indexed
    label = Column(String(20))  # e.g., "A1", "B3"

    storage_unit = relationship("StorageUnit", back_populates="cells")
    vial = relationship("Vial", back_populates="location_cell", uselist=False)


class AuditLog(Base):
    """Append-only record of every change in a lab: who did what, and the record before and
    after.

    Rows are never edited or deleted. ``is_support_action`` marks changes LabAid staff made
    while helping the lab.
    """
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_lab_created", "lab_id", "created_at"),
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        Index("ix_audit_log_action", "action"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    action = Column(String(100), nullable=False)  # e.g., "vial.opened", "lot.qc_approved"
    entity_type = Column(String(50), nullable=False)  # e.g., "vial", "lot"
    entity_id = Column(UUID(as_uuid=True), nullable=False)
    before_state = Column(Text, nullable=True)  # JSON snapshot
    after_state = Column(Text, nullable=True)  # JSON snapshot
    note = Column(Text, nullable=True)  # for corrections
    is_support_action = Column(Boolean, default=False, nullable=False, server_default="false")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")


class PlatformAuditLog(Base):
    """Append-only record of changes to LabAid's own staff accounts (super admins).

    These changes belong to no lab, so they can't go in ``audit_log``, whose rows are
    always a lab's. Rows are never edited or deleted (a database trigger refuses it).
    """
    __tablename__ = "platform_audit_log"
    __table_args__ = (Index("ix_platform_audit_log_created", "created_at"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    action = Column(String(100), nullable=False)  # e.g. "super_admin.invited"
    target_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    actor = relationship("User", foreign_keys=[actor_id])
    target_user = relationship("User", foreign_keys=[target_user_id])


class SupportTicket(Base):
    """A question or problem a lab member sent to LabAid support."""
    __tablename__ = "support_tickets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    subject = Column(String(200), nullable=False)
    message = Column(Text, nullable=False)
    status = Column(
        Enum(TicketStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=TicketStatus.OPEN,
    )
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    lab = relationship("Lab")
    creator = relationship("User")
    replies = relationship("TicketReply", back_populates="ticket", order_by="TicketReply.created_at")


class TicketReply(Base):
    """One reply on a support ticket, from the lab or from LabAid support."""
    __tablename__ = "ticket_replies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id = Column(UUID(as_uuid=True), ForeignKey("support_tickets.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    ticket = relationship("SupportTicket", back_populates="replies")
    author = relationship("User")


class LotRequest(Base):
    """A tech's request to add stock of a reagent that isn't in LabAid yet, filed when a
    scanned barcode matches nothing.

    A supervisor reviews it, can correct the details, and approving it creates the reagent,
    lot and vials in one step.
    """
    __tablename__ = "lot_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    barcode = Column(String(255), nullable=False)
    lot_number = Column(String(100), nullable=True)
    expiration_date = Column(Date, nullable=True)
    # The submitter said the vial has no expiration date printed (so a blank date is deliberate).
    no_expiration_date = Column(Boolean, nullable=False, default=False, server_default="false")
    quantity = Column(Integer, nullable=False)
    storage_unit_id = Column(UUID(as_uuid=True), ForeignKey("storage_units.id"), nullable=True)
    gs1_ai = Column(JSON, nullable=True)
    enrichment_data = Column(JSON, nullable=True)
    proposed_antibody = Column(JSON, nullable=False)
    notes = Column(Text, nullable=True)
    status = Column(
        Enum(LotRequestStatus, name='lotrequestatus', values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=LotRequestStatus.PENDING,
        index=True,
    )
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    rejection_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lab = relationship("Lab")
    submitter = relationship("User", foreign_keys=[user_id])
    reviewer = relationship("User", foreign_keys=[reviewed_by])


class ReagentOrder(Base):
    """An order for a reagent, a supply, or a free-text product not yet in inventory, from
    request to delivery.

    Low stock creates these automatically as requests. ``quantity_received`` grows with each
    partial delivery (see ``receipts``).
    """
    __tablename__ = "reagent_orders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    antibody_id = Column(UUID(as_uuid=True), ForeignKey("antibodies.id"), nullable=True, index=True)
    item_name = Column(String(300), nullable=True)  # free-text product not yet in inventory
    supply_id = Column(UUID(as_uuid=True), ForeignKey("supplies.id"), nullable=True, index=True)
    # A supply order counts packs; this is the pack size when it was ordered, so
    # receiving converts correctly even if the supply's pack size changes later.
    units_per_package = Column(Integer, nullable=True)
    vendor = Column(String(200), nullable=True)
    catalog_number = Column(String(100), nullable=True)
    quantity = Column(Integer, nullable=False)
    quantity_received = Column(Integer, nullable=False, default=0, server_default="0")
    unit_price = Column(Numeric(10, 2), nullable=True)
    cost_center = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)
    status = Column(
        Enum(ReagentOrderStatus, name="reagentorderstatus", values_callable=lambda e: [x.value for x in e]),
        nullable=False,
        default=ReagentOrderStatus.REQUESTED,
        index=True,
    )
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejection_note = Column(Text, nullable=True)
    ordered_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    ordered_at = Column(DateTime(timezone=True), nullable=True)
    po_number = Column(String(100), nullable=True)
    vendor_order_number = Column(String(100), nullable=True)
    expected_date = Column(Date, nullable=True)
    received_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    cancel_note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    antibody = relationship("Antibody")
    supply = relationship("Supply")
    receipts = relationship("ReagentOrderReceipt", back_populates="order", order_by="ReagentOrderReceipt.received_at")


class ReagentOrderReceipt(Base):
    """One delivery against an order, which may arrive in several parts. Records which lot
    or supply batch it went into.
    """
    __tablename__ = "reagent_order_receipts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id = Column(UUID(as_uuid=True), ForeignKey("reagent_orders.id", ondelete="CASCADE"), nullable=False, index=True)
    # An antibody delivery goes into a lot; a supply delivery into a supply batch.
    lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id"), nullable=True)
    supply_batch_id = Column(UUID(as_uuid=True), ForeignKey("supply_batches.id"), nullable=True)
    quantity = Column(Integer, nullable=False)
    received_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    received_at = Column(DateTime(timezone=True), server_default=func.now())

    order = relationship("ReagentOrder", back_populates="receipts")


class ReagentOrderDocument(Base):
    """A file kept with an order: packing slip, invoice, certificate of analysis, quote or other.

    Deleting only flags the row, like lot documents, so the record stays for audits.
    """
    __tablename__ = "reagent_order_documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    order_id = Column(UUID(as_uuid=True), ForeignKey("reagent_orders.id"), nullable=False, index=True)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    doc_type = Column(String(30), nullable=False, server_default="other")
    file_path = Column(String(500), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_size = Column(BigInteger, nullable=True)
    content_type = Column(String(100), nullable=True)
    checksum_sha256 = Column(String(64), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    is_deleted = Column(Boolean, default=False, nullable=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    deleted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)


# ── Cocktail Tracking ─────────────────────────────────────────────────────


class CocktailRecipe(Base):
    """A lab's recipe for mixing several antibodies into one cocktail, with how long a batch
    lasts and how often it may be renewed.
    """
    __tablename__ = "cocktail_recipes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    name = Column(String(300), nullable=False)
    description = Column(Text, nullable=True)
    shelf_life_days = Column(Integer, nullable=False)
    max_renewals = Column(Integer, nullable=True)  # null = unlimited
    is_active = Column(Boolean, default=True, nullable=False, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    lab = relationship("Lab", back_populates="cocktail_recipes")
    components = relationship(
        "CocktailRecipeComponent", back_populates="recipe",
        cascade="all, delete-orphan", order_by="CocktailRecipeComponent.ordinal",
    )
    lots = relationship("CocktailLot", back_populates="recipe")


class CocktailRecipeComponent(Base):
    """One ingredient of a cocktail recipe: a reagent from inventory or a free-text item, with its volume."""
    __tablename__ = "cocktail_recipe_components"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recipe_id = Column(UUID(as_uuid=True), ForeignKey("cocktail_recipes.id", ondelete="CASCADE"), nullable=False, index=True)
    antibody_id = Column(UUID(as_uuid=True), ForeignKey("antibodies.id"), nullable=True)
    free_text_name = Column(String(300), nullable=True)
    volume_ul = Column(Integer, nullable=True)
    ordinal = Column(Integer, nullable=False, default=0)

    recipe = relationship("CocktailRecipe", back_populates="components")
    antibody = relationship("Antibody")


class CocktailLot(Base):
    """One batch mixed from a cocktail recipe, with its own expiry, QC status and storage
    spot.

    Renewing extends the expiry up to the recipe's limit, and each renewal needs its own QC
    sign-off.
    """
    __tablename__ = "cocktail_lots"
    __table_args__ = (
        Index("ix_cocktail_lots_lab_recipe", "lab_id", "recipe_id"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recipe_id = Column(UUID(as_uuid=True), ForeignKey("cocktail_recipes.id"), nullable=False)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    lot_number = Column(String(100), nullable=False)
    vendor_barcode = Column(String(255), nullable=True, index=True)
    preparation_date = Column(Date, nullable=False)
    expiration_date = Column(Date, nullable=False)
    status = Column(
        Enum(CocktailLotStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=CocktailLotStatus.ACTIVE,
    )
    qc_status = Column(
        Enum(QCStatus, values_callable=lambda e: [x.value for x in e]),
        nullable=False, default=QCStatus.PENDING,
    )
    qc_approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    qc_approved_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    renewal_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_renewed_at = Column(DateTime(timezone=True), nullable=True)
    location_cell_id = Column(UUID(as_uuid=True), ForeignKey("storage_cells.id"), nullable=True)
    is_archived = Column(Boolean, default=False, nullable=False, server_default="false")
    archive_note = Column(Text, nullable=True)
    test_count = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    recipe = relationship("CocktailRecipe", back_populates="lots")
    lab = relationship("Lab")
    qc_approver = relationship("User", foreign_keys=[qc_approved_by])
    creator = relationship("User", foreign_keys=[created_by])
    location_cell = relationship("StorageCell")
    source_lots = relationship(
        "CocktailLotSource", back_populates="cocktail_lot",
        cascade="all, delete-orphan",
    )
    documents = relationship("CocktailLotDocument", back_populates="cocktail_lot")


class CocktailLotSource(Base):
    """Which reagent lot went into each ingredient of a cocktail batch, so a bad lot can be
    traced to every batch that used it.
    """
    __tablename__ = "cocktail_lot_sources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cocktail_lot_id = Column(UUID(as_uuid=True), ForeignKey("cocktail_lots.id", ondelete="CASCADE"), nullable=False, index=True)
    component_id = Column(UUID(as_uuid=True), ForeignKey("cocktail_recipe_components.id"), nullable=False)
    source_lot_id = Column(UUID(as_uuid=True), ForeignKey("lots.id"), nullable=False)

    cocktail_lot = relationship("CocktailLot", back_populates="source_lots")
    component = relationship("CocktailRecipeComponent")
    source_lot = relationship("Lot")


class CocktailLotDocument(Base):
    """A file attached to a cocktail batch, such as its QC record. ``renewal_number`` ties
    it to the renewal it documents.
    """
    __tablename__ = "cocktail_lot_documents"
    __table_args__ = (
        Index('ix_cocktail_lot_documents_lot_id_not_deleted', 'cocktail_lot_id', postgresql_where=text("is_deleted = false")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    cocktail_lot_id = Column(UUID(as_uuid=True), ForeignKey("cocktail_lots.id"), nullable=False)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_name = Column(String(255), nullable=False)
    file_size = Column(BigInteger, nullable=True)
    content_type = Column(String(100), nullable=True)
    checksum_sha256 = Column(String(64), nullable=True)
    description = Column(String(500), nullable=True)
    is_qc_document = Column(Boolean, default=False, nullable=False, server_default="false")
    renewal_number = Column(Integer, nullable=False, server_default="0")
    storage_class = Column(String(20), nullable=True, server_default="hot")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    is_deleted = Column(Boolean, default=False, nullable=False, server_default="false")
    deleted_at = Column(DateTime(timezone=True), nullable=True)
    deleted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    cocktail_lot = relationship("CocktailLot", back_populates="documents")
    user = relationship("User", foreign_keys=[user_id])


# ── Demo Environment ──────────────────────────────────────────────────────


class DemoLead(Base):
    """Someone who asked to try LabAid, and the demo lab they were given.

    ``status`` tracks the request, for example waitlisted, notified, active once they sign
    in, and completed. Login counts show the super admin who actually used the demo.
    """
    __tablename__ = "demo_leads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, default="claimed", server_default="claimed")
    demo_lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=True)
    source = Column(String(100), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    claimed_ip = Column(String(45), nullable=True)
    notified_at = Column(DateTime(timezone=True), nullable=True)
    login_count = Column(Integer, nullable=False, default=0, server_default="0")
    last_login_at = Column(DateTime(timezone=True), nullable=True)

    demo_lab = relationship("Lab")


# ── Stripe Billing ────────────────────────────────────────────────────────


class StripeEvent(Base):
    """Ids of Stripe webhook events already processed, so a repeated delivery is skipped.
    Rows older than 30 days are deleted.
    """
    __tablename__ = "stripe_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    stripe_event_id = Column(String(255), nullable=False, unique=True, index=True)
    event_type = Column(String(100), nullable=False)
    processed_at = Column(DateTime(timezone=True), server_default=func.now())


# ── Shared Vendor Catalog ─────────────────────────────────────────────────


class VendorCatalog(Base):
    """
    Cross-lab shared catalog of vendor products.

    This table is NOT scoped by lab_id - it's a shared resource that learns
    product info from all labs. When a lab registers a lot with a barcode,
    the product info is upserted here so future scans can auto-populate.

    Key design decisions:
    - Two lookup paths: GTIN (for GS1) or catalog_number (for vendor-specific formats)
    - vendor is informational only, NOT part of the unique key
    - use_count tracks agreements (labs that used data as-is)
    - conflict_count tracks disagreements (labs that entered different data)
    - Normalized columns enable fuzzy matching across formatting differences
    """
    __tablename__ = "vendor_catalog"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # Lookup keys (exactly one should be set)
    gtin = Column(String(14), nullable=True)  # For GS1 barcodes (globally unique)
    catalog_number = Column(String(50), nullable=True)  # For vendor-specific formats

    # Vendor is informational only (from GUDID or inferred from barcode format)
    vendor = Column(String(255), nullable=True)

    # Product attributes
    designation = Column(String(10))  # "asr", "ruo", "ivd"

    # For RUO/ASR products
    target = Column(String(100))  # Display: "CD-45"
    target_normalized = Column(String(100))  # Match: "CD45"
    fluorochrome = Column(String(100))  # Display: "APC-R700"
    fluorochrome_normalized = Column(String(100))  # Match: "APCR700"
    clone = Column(String(100))

    # For IVD products
    product_name = Column(String(255))  # Display name
    product_name_normalized = Column(String(255))  # Match value

    # Confidence tracking
    use_count = Column(Integer, default=1, nullable=False)  # Labs that AGREED
    conflict_count = Column(Integer, default=0, nullable=False)  # Labs that DISAGREED
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now())
    last_used_at = Column(DateTime(timezone=True), server_default=func.now())
    created_by_lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=True)

    __table_args__ = (
        Index('idx_vendor_catalog_normalized', 'target_normalized', 'fluorochrome_normalized'),
        Index('idx_vendor_catalog_gtin', 'gtin', unique=True, postgresql_where=text("gtin IS NOT NULL")),
        Index('idx_vendor_catalog_catalog_number', 'catalog_number', unique=True, postgresql_where=text("catalog_number IS NOT NULL")),
    )


# ── General Lab Supplies ─────────────────────────────────────────────────


class SupplyMovementKind(str, enum.Enum):
    """Why a supply's count changed: a delivery, use, a stock count, or a discard."""
    RECEIVED = "received"
    USED = "used"
    COUNTED = "counted"
    DISCARDED = "discarded"


class Supply(Base):
    """A non-antibody item the lab stocks: gloves, tips, tubes, buffers.

    Stock is counted in the unit techs use (``unit_name``, e.g. "box"). Items
    are often bought in a bigger pack (``package_name``, e.g. "case") holding
    ``units_per_package`` units, so ordering and receiving convert between the
    two while everyone on the bench sees one number.
    """
    __tablename__ = "supplies"
    __table_args__ = (
        Index("ix_supplies_lab_barcode", "lab_id", "barcode"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    category = Column(String(100), nullable=True)
    vendor = Column(String(200), nullable=True)
    catalog_number = Column(String(100), nullable=True)
    barcode = Column(String(255), nullable=True)
    location = Column(String(200), nullable=True)
    unit_name = Column(String(30), nullable=False, default="each", server_default="each")
    package_name = Column(String(30), nullable=True)
    units_per_package = Column(Integer, nullable=False, default=1, server_default="1")
    low_stock_threshold = Column(Integer, nullable=True)  # in units
    reorder_quantity = Column(Integer, nullable=True)  # in packages
    max_stock = Column(Integer, nullable=True)  # in units; more on hand is overstock
    overstock_alert_sent_at = Column(DateTime(timezone=True), nullable=True)
    tracks_expiry = Column(Boolean, nullable=False, default=False, server_default="false")
    notes = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    batches = relationship("SupplyBatch", back_populates="supply", order_by="SupplyBatch.received_at")


class SupplyBatch(Base):
    """Units of a supply on the shelf.

    An expiry-tracked supply gets one batch per lot received, so each lot keeps
    its own expiry and techs use the soonest-expiring first. Any other supply
    keeps a single batch with no lot, so its count is one number.
    """
    __tablename__ = "supply_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    supply_id = Column(UUID(as_uuid=True), ForeignKey("supplies.id"), nullable=False, index=True)
    lot_number = Column(String(100), nullable=True)
    expiration_date = Column(Date, nullable=True)
    quantity = Column(Integer, nullable=False, default=0, server_default="0")
    received_at = Column(DateTime(timezone=True), server_default=func.now())

    supply = relationship("Supply", back_populates="batches")


class SupplyMovement(Base):
    """One change to a supply's stock, kept so labs can see usage over time.

    ``quantity`` is the signed change in units (negative for use and discards).
    """
    __tablename__ = "supply_movements"
    __table_args__ = (
        Index("ix_supply_movements_supply_created", "supply_id", "created_at"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    lab_id = Column(UUID(as_uuid=True), ForeignKey("labs.id"), nullable=False, index=True)
    supply_id = Column(UUID(as_uuid=True), ForeignKey("supplies.id"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("supply_batches.id"), nullable=True)
    kind = Column(String(20), nullable=False)
    quantity = Column(Integer, nullable=False)
    note = Column(Text, nullable=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")
