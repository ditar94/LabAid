"""Pydantic request and response shapes for the API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.models.models import AuthProviderType, CocktailLotStatus, Designation, LotRequestStatus, QCStatus, ReagentOrderStatus, TicketStatus, UserRole, VialStatus


# ── Auth ───────────────────────────────────────────────────────────────────


class LoginRequest(BaseModel):
    """Email and password for password sign-in. The rate limit and lockout live on the route."""
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """A session token, for API clients. Browsers get the same token as an HttpOnly cookie."""
    access_token: str
    token_type: str = "bearer"


class ImpersonateRequest(BaseModel):
    """The lab a super admin wants to open as support."""
    lab_id: UUID


class ImpersonateResponse(BaseModel):
    """The support session token and the lab it opens, so the app can show which lab is being viewed."""
    token: str
    lab_id: UUID
    lab_name: str


class UserOut(BaseModel):
    """A person as the app shows them. ``primary_user_id`` is set on an extra lab seat and
    points to the person's home account.
    """
    id: UUID
    lab_id: UUID | None
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    must_change_password: bool = False
    # Set on a seat for someone whose login lives in a sister lab.
    primary_user_id: UUID | None = None

    class Config:
        from_attributes = True


class UserCreate(BaseModel):
    """A new person for the admin's lab; they get an invite email to set their password."""
    email: EmailStr
    full_name: str
    role: UserRole = UserRole.TECH


class UserCreateResponse(UserOut):
    """The new person, and whether the invite was emailed.

    ``set_password_link`` is filled only where email is off (local dev).
    ``joined_existing_account`` means the email already had a LabAid account, so they got a
    seat in this lab instead of a new login.
    """
    invite_sent: bool
    set_password_link: str | None = None
    # True when the person already had a login in a sister lab and was given
    # a seat here instead of an invite.
    joined_existing_account: bool = False


class SuperAdminInvite(BaseModel):
    """Someone to invite as a LabAid super admin; they get an email to set their password."""
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)


class SuperAdminUpdate(BaseModel):
    """Deactivate (``False``) or reactivate (``True``) a super admin."""
    is_active: bool


class SuperAdminOut(BaseModel):
    """A super admin as the Super admins screen lists them.

    ``invite_pending`` means they haven't set a password yet; ``invite_expires_at`` says
    when their current link stops working.
    """
    id: UUID
    email: str
    full_name: str
    is_active: bool
    invite_pending: bool
    invite_expires_at: datetime | None = None
    created_at: datetime | None = None
    # Set only by invite and resend: whether the email went out.
    invite_sent: bool | None = None
    # Filled only where email is off (local dev), like UserCreateResponse.
    set_password_link: str | None = None


class SuperAdminHistoryOut(BaseModel):
    """One change to the super admin list, newest first on the screen."""
    id: UUID
    action: str
    actor_name: str
    target_name: str
    note: str | None = None
    created_at: datetime | None = None


class LabSeatOut(BaseModel):
    """A lab the signed-in person can switch to."""
    lab_id: UUID
    lab_name: str
    role: UserRole
    is_current: bool
    # Set when the lab only accepts SSO: switching goes through this provider.
    sso_provider: str | None = None


class SwitchLabRequest(BaseModel):
    """The lab to switch to, for someone with seats in more than one lab."""
    lab_id: UUID


class OrganizationCreate(BaseModel):
    """Name for a new organization (a group of labs that share people)."""
    name: str = Field(min_length=1, max_length=200)


class OrganizationOut(BaseModel):
    """An organization and its labs that haven't been deleted."""
    id: UUID
    name: str
    lab_ids: list[UUID]


class SiteCreate(BaseModel):
    """Name for a new sister site."""
    name: str = Field(min_length=1, max_length=200)


class SiteOut(BaseModel):
    """The site just added, so the frontend can switch into it."""
    lab_id: UUID
    lab_name: str


class LabOrganizationUpdate(BaseModel):
    """The organization to put a lab in, or null to take it out."""
    organization_id: UUID | None


class LabOverviewRow(BaseModel):
    """One lab's numbers on the organization overview."""
    lab_id: UUID
    lab_name: str
    role: UserRole
    is_current: bool
    low_stock_reagents: int
    low_stock_supplies: int
    overstocked: int
    expiring_lots: int
    pending_qc: int
    open_orders: int
    spend_this_month: str
    unpriced_orders_this_month: int


class ChangePasswordRequest(BaseModel):
    """The current password, to prove it's the account owner, and the new one."""
    current_password: str | None = None
    new_password: str


class ResetPasswordResponse(BaseModel):
    """Whether the reset email went out. The link itself is returned only where email is off (local dev)."""
    email_sent: bool
    set_password_link: str | None = None


class ForgotPasswordRequest(BaseModel):
    """Email for a reset link. The answer is the same whether or not the account exists."""
    email: EmailStr


class AcceptInviteRequest(BaseModel):
    """The token from an invite or reset email, and the password the person chose."""
    token: str
    password: str


class SignupRequest(BaseModel):
    """A self-service sign-up: the first lab admin and the lab they are creating, which starts a trial."""
    email: EmailStr
    password: str
    full_name: str
    lab_name: str


class UserUpdateRequest(BaseModel):
    """An admin's change to a person's email or active state. Role changes use ``RoleUpdateRequest``."""
    email: EmailStr | None = None
    is_active: bool | None = None


class RoleUpdateRequest(BaseModel):
    """A person's new role. The route refuses roles above the caller's own and removing the last lab admin."""
    role: UserRole


# ── Auth Providers ─────────────────────────────────────────────────────────


class AuthProviderCreate(BaseModel):
    """A new sign-in method for a lab. ``config`` must hold the fields its provider type needs."""
    lab_id: UUID
    provider_type: AuthProviderType
    config: dict = {}
    email_domain: str | None = None
    is_enabled: bool = True


class AuthProviderUpdate(BaseModel):
    """Changes to a sign-in method. A config without ``client_secret`` keeps the stored secret."""
    config: dict | None = None
    email_domain: str | None = None
    is_enabled: bool | None = None


class AuthProviderOut(BaseModel):
    """A lab's sign-in method, with the client secret masked in ``config``."""
    id: UUID
    lab_id: UUID
    provider_type: AuthProviderType
    config: dict
    email_domain: str | None
    is_enabled: bool
    created_at: datetime

    class Config:
        from_attributes = True


class DiscoverRequest(BaseModel):
    """The email typed at step one of sign-in, used to decide whether to offer SSO, a password, or both."""
    email: EmailStr


class DiscoverResponse(BaseModel):
    """Which sign-in methods (password, SSO providers) the email's lab offers, for the two-step login."""
    providers: list[str]


# ── Lab ────────────────────────────────────────────────────────────────────


class LabCreate(BaseModel):
    """Name for a lab a super admin creates by hand."""
    name: str


class Lab(BaseModel):
    """A lab as the API returns it, including its billing state and admin suspension."""
    id: UUID
    name: str
    organization_id: UUID | None = None
    is_active: bool
    suspended_by_admin: bool = False
    billing_status: str = "trial"
    billing_updated_at: datetime | None = None
    trial_ends_at: datetime | None = None
    stripe_customer_id: str | None = None
    stripe_subscription_id: str | None = None
    billing_email: str | None = None
    current_period_end: datetime | None = None
    cancellation_reason: str | None = None
    plan_tier: str = "standard"
    settings: dict = {}
    created_at: datetime
    deleted_at: datetime | None = None
    deletion_requested_at: datetime | None = None
    is_demo: bool = False
    demo_status: str | None = None
    demo_assigned_email: str | None = None
    demo_expires_at: datetime | None = None
    demo_assigned_at: datetime | None = None
    demo_reset_at: datetime | None = None
    demo_cycle_count: int = 0

    class Config:
        from_attributes = True


class LabSuspensionUpdate(BaseModel):
    """Suspend a lab (true) or lift a super admin's suspension (false)."""
    suspended: bool


class BillingStatusUpdate(BaseModel):
    """A billing status a super admin sets by hand, for labs billed outside Stripe."""
    billing_status: str  # trial, active, past_due, cancelled


class TrialEndsAtUpdate(BaseModel):
    """A new trial end date a super admin sets, usually to extend a trial."""
    trial_ends_at: datetime | None


class LabRename(BaseModel):
    """A lab's new name."""
    name: str = Field(min_length=1, max_length=200)


class LabSettingsUpdate(BaseModel):
    """The lab's feature switches and preferences. Fields left out stay as they are; only a
    super admin can change ``sso_enabled``.
    """
    sealed_counts_only: bool | None = None
    expiry_warn_days: int | None = None
    qc_doc_required: bool | None = None
    support_access_enabled: bool | None = None
    storage_enabled: bool | None = None
    cocktails_enabled: bool | None = None
    sso_enabled: bool | None = None
    setup_complete: bool | None = None
    billing_url: str | None = None
    order_approval_required: bool | None = None
    flag_low_stock: bool | None = None
    daily_alert_email: bool | None = None
    monthly_spend_email: bool | None = None
    supplies_enabled: bool | None = None


class SetupRequest(BaseModel):
    """The first super admin account, created once on a fresh install."""
    email: EmailStr
    password: str
    full_name: str


# ── Fluorochrome ───────────────────────────────────────────────────────────


class FluorochromeCreate(BaseModel):
    """A dye to add to the lab's list, with the color it is shown in."""
    name: str
    color: str


class FluorochromeUpdate(BaseModel):
    """A new display color for a dye."""
    color: str


class FluorochromeOut(BaseModel):
    """A dye on the lab's list and its display color."""
    id: UUID
    lab_id: UUID
    name: str
    color: str

    class Config:
        from_attributes = True


# ── Reagent Components ─────────────────────────────────────────────────────


class ReagentComponentBase(BaseModel):
    """One target and dye inside a multi-color IVD kit."""
    target: str
    fluorochrome: str
    clone: str | None = None
    ordinal: int = 0


class ReagentComponentOut(ReagentComponentBase):
    """A kit component as stored."""
    id: UUID

    class Config:
        from_attributes = True


# ── Antibody ───────────────────────────────────────────────────────────────


class AntibodyCreate(BaseModel):
    """A new reagent: an antibody (target and dye) or an IVD kit (name and components), with
    its stock rules.
    """
    target: str | None = None
    fluorochrome: str | None = None
    clone: str | None = None
    vendor: str | None = None
    catalog_number: str | None = None
    designation: Designation = Designation.RUO
    name: str | None = None
    short_code: str | None = None
    color: str | None = None
    stability_days: int | None = None
    low_stock_threshold: int | None = None
    approved_low_threshold: int | None = None
    reorder_quantity: int | None = Field(default=None, ge=1)
    max_stock: int | None = Field(default=None, ge=1)
    components: list[ReagentComponentBase] | None = None

    @model_validator(mode="after")
    def check_required_fields(self):
        """An IVD kit is identified by its product name and short code; an RUO or ASR
        antibody by its target and dye. Require whichever pair applies.
        """
        if self.designation == Designation.IVD:
            if not self.name or not self.name.strip():
                raise ValueError("Product name is required for IVD reagents")
            if not self.short_code or not self.short_code.strip():
                raise ValueError("Short code is required for IVD reagents")
        else:
            if not self.target or not self.target.strip():
                raise ValueError("Target is required for RUO/ASR antibodies")
            if not self.fluorochrome or not self.fluorochrome.strip():
                raise ValueError("Fluorochrome is required for RUO/ASR antibodies")
        return self


class AntibodyUpdate(BaseModel):
    """Changes to a reagent. Fields left out stay as they are; sending ``components``
    replaces the kit's list.
    """
    target: str | None = None
    fluorochrome: str | None = None
    clone: str | None = None
    vendor: str | None = None
    catalog_number: str | None = None
    designation: Designation | None = None
    name: str | None = None
    short_code: str | None = None
    color: str | None = None
    stability_days: int | None = None
    low_stock_threshold: int | None = None
    approved_low_threshold: int | None = None
    reorder_quantity: int | None = Field(default=None, ge=1)
    max_stock: int | None = Field(default=None, ge=1)
    components: list[ReagentComponentBase] | None = None


class AntibodyArchiveRequest(BaseModel):
    """Why a reagent is being archived, kept in the audit log."""
    note: str | None = None


class AntibodyOut(BaseModel):
    """A reagent and its stock rules, as lists and detail views show it."""
    id: UUID
    lab_id: UUID
    target: str | None
    fluorochrome: str | None
    clone: str | None
    vendor: str | None
    catalog_number: str | None
    designation: Designation
    name: str | None
    short_code: str | None = None
    color: str | None = None
    stability_days: int | None
    low_stock_threshold: int | None
    approved_low_threshold: int | None
    reorder_quantity: int | None = None
    max_stock: int | None = None
    components: list[ReagentComponentOut] = []
    is_active: bool
    created_at: datetime

    class Config:
        from_attributes = True


# ── Lot ────────────────────────────────────────────────────────────────────


class LotCreate(BaseModel):
    """A new lot of a reagent, usually from a scan.

    The ``barcode_*`` fields come from the parsed barcode and let LabAid add the product to
    the shared catalog other labs match against.
    """
    antibody_id: UUID
    lot_number: str
    vendor_barcode: str | None = None
    expiration_date: date | None = None
    # Set when the vial has no expiration date printed; otherwise expiration_date is required.
    no_expiration_date: bool = False
    gs1_ai: dict | None = None
    # Barcode enrichment metadata for shared catalog updates
    barcode_format: str | None = None  # "gs1" or "sysmex"
    barcode_gtin: str | None = None  # GTIN from GS1 barcode (unique key for catalog)
    barcode_vendor: str | None = None  # Vendor from barcode (informational)
    barcode_catalog_number: str | None = None  # Catalog number from barcode


class LotArchiveRequest(BaseModel):
    """Why a lot is being archived, kept in the audit log."""
    note: str | None = None


class LotOut(BaseModel):
    """A lot with its expiry and QC sign-off."""
    id: UUID
    antibody_id: UUID
    lab_id: UUID
    lot_number: str
    vendor_barcode: str | None
    gs1_ai: dict | None = None
    expiration_date: date | None
    qc_status: QCStatus
    qc_approved_by: UUID | None
    qc_approved_at: datetime | None
    is_archived: bool = False
    archive_note: str | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class VialCounts(BaseModel):
    """How many of a lot's vials are sealed, opened and used up."""
    sealed: int = 0
    opened: int = 0
    depleted: int = 0
    total: int = 0


class LotDocumentOut(BaseModel):
    """A file attached to a lot. The checksum shows the file is unchanged since upload."""
    id: UUID
    lot_id: UUID
    file_name: str
    file_size: int | None = None
    content_type: str | None = None
    checksum_sha256: str | None = None
    description: str | None = None
    is_qc_document: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


class LotDocumentUpdate(BaseModel):
    """A new description for a lot file, or whether it counts as the lot's QC record."""
    description: str | None = None
    is_qc_document: bool | None = None


class LotStorageLocation(BaseModel):
    """A storage unit holding some of a lot's sealed vials."""
    unit_id: UUID
    unit_name: str
    is_temporary: bool = False
    vial_count: int


class LotWithCounts(LotOut):
    """A lot with its vial counts, files and storage spots, for the inventory page.

    ``is_split`` is true when its vials sit in more than one unit; ``has_temp_storage``
    flags vials still waiting to be placed.
    """
    vial_counts: VialCounts = VialCounts()
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None
    documents: list[LotDocumentOut] = []
    has_qc_document: bool = False
    storage_locations: list[LotStorageLocation] = []
    has_temp_storage: bool = False
    is_split: bool = False  # True when vials are in multiple containers


class LotUpdate(BaseModel):
    """A correction to a lot's number, barcode or expiry. ``reason`` is required and goes in the audit log."""
    lot_number: str | None = None
    vendor_barcode: str | None = None
    expiration_date: date | None = None
    # Required to change the lot number or expiration date of a QC-approved lot; kept in the audit note.
    reason: str | None = Field(None, max_length=500)


class StockCountEntry(BaseModel):
    """One row of a stock count: sealed vials of a lot found in one storage unit."""
    lot_id: UUID
    # The unit the vials were counted in; None for vials with no storage location.
    storage_unit_id: UUID | None = None
    counted: int = Field(ge=0, le=1000)


class StockCountRequest(BaseModel):
    """A stock count, saved all together. A ``note`` is required when any count differs from LabAid."""
    entries: list[StockCountEntry] = Field(min_length=1, max_length=2000)
    note: str | None = Field(None, max_length=500)


class StockCountResult(BaseModel):
    """How many rows changed, and how many extra vials went to temporary storage because
    their box was full.
    """
    counted: int
    changed: int
    # Extra vials that didn't fit in their unit and went to temporary storage
    to_temporary: int = 0


class LotUpdateQC(BaseModel):
    """A QC decision on a lot, with an optional note for the audit log."""
    qc_status: QCStatus
    # Why the lot passed or failed, kept in the audit log. Required to fail a lot.
    note: str | None = Field(None, max_length=1000)


# ── Antibody Search ───────────────────────────────────────────────────────


class LotSummary(BaseModel):
    """A lot inside a reagent search result."""
    id: UUID
    lot_number: str
    vendor_barcode: str | None = None
    expiration_date: date | None
    qc_status: QCStatus
    vial_counts: VialCounts = VialCounts()
    is_archived: bool = False
    created_at: datetime | None = None


class StorageLocation(BaseModel):
    """Where a reagent's sealed vials are, by unit, for the search result."""
    unit_id: UUID
    unit_name: str
    temperature: str | None
    vial_ids: list[UUID]


class AntibodySearchResult(BaseModel):
    """A reagent that matched a search, with its lots, total counts and storage spots."""
    antibody: AntibodyOut
    lots: list[LotSummary]
    total_vial_counts: VialCounts = VialCounts()
    storage_locations: list[StorageLocation]


# ── Vial ───────────────────────────────────────────────────────────────────


class VialIntakeRequest(BaseModel):
    """Vials of a lot to receive, and the unit to place them in (temporary storage if none)."""
    lot_id: UUID
    quantity: int
    storage_unit_id: UUID | None = None  # optionally assign to storage


class VialOut(BaseModel):
    """One vial: its status, cell, and who opened or used it up and when."""
    id: UUID
    lot_id: UUID
    lab_id: UUID
    status: VialStatus
    location_cell_id: UUID | None
    received_at: datetime
    opened_at: datetime | None
    opened_by: UUID | None
    open_expiration: date | None
    depleted_at: datetime | None
    depleted_by: UUID | None

    class Config:
        from_attributes = True


class VialOpenRequest(BaseModel):
    """The cell of the vial a tech is opening.

    ``qc_override_reason`` is needed to open from a lot pending QC or past expiry, and goes
    in the audit log.
    """
    cell_id: UUID  # user must click the specific cell
    # Why a lot that hasn't passed QC is being opened; required with force on a pending lot
    qc_override_reason: str | None = Field(None, max_length=500)


class BulkOpenRequest(BaseModel):
    """Several vials to open at once.

    ``force`` with ``qc_override_reason`` allows lots pending QC or past expiry;
    ``skip_older_lot_note`` records why an older lot wasn't used first.
    """
    cell_ids: list[UUID]
    force: bool = False
    qc_override_reason: str | None = Field(None, max_length=500)
    skip_older_lot_note: str | None = None


class BulkDepleteRequest(BaseModel):
    """Opened vials to mark used up at once."""
    vial_ids: list[UUID]


class VialCorrectionRequest(BaseModel):
    """Why a vial action is being undone, kept in the audit log."""
    note: str  # reason for correction


class VialMoveRequest(BaseModel):
    """Vials to move to another unit, either from a starting cell, into chosen cells, or
    into the first free cells.
    """
    vial_ids: list[UUID]
    target_unit_id: UUID
    start_cell_id: UUID | None = None  # Optional: specify starting cell, otherwise auto-assign
    target_cell_ids: list[UUID] | None = None  # Optional: place vials into exactly these cells


class VialMoveResult(BaseModel):
    """How many vials moved and where they ended up."""
    moved_count: int
    vials: list["VialOut"]


# ── Storage ────────────────────────────────────────────────────────────────


class StorageUnitCreate(BaseModel):
    """A new box or rack and its grid size."""
    name: str
    rows: int
    cols: int
    temperature: str | None = None


class StorageUnitOut(BaseModel):
    """A storage unit. ``is_temporary`` marks the lab's holding area for vials not yet placed."""
    id: UUID
    lab_id: UUID
    name: str
    rows: int
    cols: int
    temperature: str | None
    is_active: bool
    is_temporary: bool = False
    created_at: datetime

    class Config:
        from_attributes = True


class VialSummary(BaseModel):
    """The vial in a grid cell, with enough of its lot and reagent to label and color the cell."""
    id: UUID
    lot_id: UUID
    antibody_id: UUID | None = None
    status: VialStatus
    lot_number: str | None = None
    expiration_date: date | None = None
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None
    antibody_name: str | None = None
    antibody_short_code: str | None = None
    color: str | None = None
    qc_status: str | None = None

    class Config:
        from_attributes = True


class StorageCellOut(BaseModel):
    """One grid cell and the vial in it, if any."""
    id: UUID
    storage_unit_id: UUID
    row: int
    col: int
    label: str | None
    vial_id: UUID | None = None
    vial: VialSummary | None = None

    class Config:
        from_attributes = True


class StorageGridOut(BaseModel):
    """A storage unit with all its cells, to draw the grid."""
    unit: StorageUnitOut
    cells: list[StorageCellOut]


# ── Scan / Identify ───────────────────────────────────────────────────────


class ScanLookupRequest(BaseModel):
    """A scanned barcode to look up in the lab's lots."""
    barcode: str


class OlderLotSummary(BaseModel):
    """An earlier-expiring lot of the same reagent that still has sealed vials, so the tech
    is told to use it first.
    """
    id: UUID
    lot_number: str
    vendor_barcode: str | None
    created_at: datetime
    sealed_count: int
    storage_summary: str

    class Config:
        from_attributes = True


class OlderCocktailLotSummary(BaseModel):
    """An earlier cocktail batch of the same recipe that should be used first."""
    id: UUID
    lot_number: str
    preparation_date: date
    expiration_date: date
    qc_status: str
    renewal_count: int
    test_count: int | None = None

    class Config:
        from_attributes = True


class ScanLookupResult(BaseModel):
    """What a scan found: the lot, its reagent, vials and grids, plus warnings.

    ``older_lots`` lists lots to use first; ``is_current_lot`` means this is already the lot
    to use. The cocktail fields are filled instead when the barcode is a cocktail batch.
    """
    lot: LotOut | None = None
    antibody: AntibodyOut | None = None
    vials: list[VialOut] = []
    opened_vials: list[VialOut] = []
    storage_grids: list[StorageGridOut] = []
    qc_warning: str | None = None
    older_lots: list[OlderLotSummary] = []
    is_current_lot: bool = False
    # Cocktail fields (populated when is_cocktail=True)
    is_cocktail: bool = False
    cocktail_lot: "CocktailLotWithDetails | None" = None
    cocktail_recipe: "CocktailRecipeOut | None" = None
    older_cocktail_lots: list[OlderCocktailLotSummary] = []


class ScanEnrichRequest(BaseModel):
    """A barcode that matched no lot, to parse and look up for a new lot form."""
    barcode: str


class GUDIDDevice(BaseModel):
    """A product found in the FDA's device database (GUDID) for a barcode's GTIN."""
    brand_name: str
    company_name: str
    catalog_number: str
    description: str


class ScanEnrichResult(BaseModel):
    """What could be read from an unknown barcode and found about it, to prefill the new lot
    form.

    Combines the parsed GS1 or Sysmex fields, FDA device records, and the shared catalog
    other labs built, with counts that say how much to trust a catalog match.
    """
    parsed: bool
    format: str | None = None  # "gs1" or "sysmex"
    gtin: str | None = None
    lot_number: str | None = None
    expiration_date: date | None = None
    serial: str | None = None
    catalog_number: str | None = None
    vendor: str | None = None
    all_ais: dict | None = None
    gudid_devices: list[GUDIDDevice] = []
    suggested_designation: str | None = None
    warnings: list[str] = []

    # Shared catalog fields (populated for Sysmex barcodes)
    target: str | None = None
    fluorochrome: str | None = None
    clone: str | None = None
    target_normalized: str | None = None
    fluorochrome_normalized: str | None = None
    product_name: str | None = None

    # Confidence indicators
    catalog_use_count: int | None = None
    catalog_conflict_count: int | None = None
    from_shared_catalog: bool = False

    # Variations entered by other labs (for suggestions UI)
    fluorochrome_variations: list[str] = []

    # Vendor suggestion (fuzzy match when vendor doesn't match exactly)
    vendor_suggestion: str | None = None


class ReturnToStorageRequest(BaseModel):
    """The cell to put an opened vial back in, for labs that keep open vials between runs."""
    cell_id: UUID


# ── Audit ──────────────────────────────────────────────────────────────────


class AuditLogOut(BaseModel):
    """An audit entry, with names and links to the lot, reagent or cocktail it concerns, for
    the audit log page.
    """
    id: UUID
    lab_id: UUID
    user_id: UUID
    user_full_name: str | None = None
    action: str
    entity_type: str
    entity_id: UUID
    entity_label: str | None = None
    lot_id: UUID | None = None
    antibody_id: UUID | None = None
    cocktail_recipe_id: UUID | None = None
    cocktail_lot_id: UUID | None = None
    is_support_action: bool = False
    before_state: str | None
    after_state: str | None
    note: str | None
    created_at: datetime

    class Config:
        from_attributes = True


class AuditLogRangeOut(BaseModel):
    """The oldest and newest audit entry times, to bound the date filter."""
    min_created_at: datetime | None = None
    max_created_at: datetime | None = None


# ── Support Tickets ──────────────────────────────────────────────────


class TicketCreate(BaseModel):
    """A new support ticket from a lab member."""
    subject: str
    message: str


class TicketReplyCreate(BaseModel):
    """A reply on a support ticket."""
    message: str


class TicketUpdateStatus(BaseModel):
    """A support ticket's new status."""
    status: TicketStatus


class TicketReplyOut(BaseModel):
    """A reply on a support ticket, with its author's name."""
    id: UUID
    ticket_id: UUID
    user_id: UUID
    user_name: str
    message: str
    created_at: datetime


class TicketOut(BaseModel):
    """A support ticket with its replies, and the lab it came from for the support inbox."""
    id: UUID
    lab_id: UUID
    user_id: UUID
    user_name: str
    lab_name: str
    subject: str
    message: str
    status: TicketStatus
    created_at: datetime
    updated_at: datetime
    replies: list[TicketReplyOut] = []


# ── Global Search (Super Admin) ──────────────────────────────────────


class GlobalSearchLab(BaseModel):
    """A lab found by the super admin's search across all labs."""
    id: UUID
    name: str
    is_active: bool


class GlobalSearchAntibody(BaseModel):
    """A reagent found by the super admin's search, with the lab it belongs to."""
    id: UUID
    lab_id: UUID
    lab_name: str
    target: str | None
    fluorochrome: str | None
    clone: str | None
    vendor: str | None
    catalog_number: str | None
    designation: Designation
    name: str | None
    short_code: str | None = None
    color: str | None = None
    components: list[ReagentComponentOut] = []


class GlobalSearchLot(BaseModel):
    """A lot found by the super admin's search, with the lab it belongs to."""
    id: UUID
    lab_id: UUID
    lab_name: str
    lot_number: str
    antibody_target: str | None
    antibody_fluorochrome: str | None
    # IVD kits have a product name and no target or fluorochrome.
    antibody_name: str | None = None
    qc_status: QCStatus
    vendor_barcode: str | None


class GlobalSearchResult(BaseModel):
    """Labs, reagents and lots matching the super admin's search."""
    labs: list[GlobalSearchLab] = []
    antibodies: list[GlobalSearchAntibody] = []
    lots: list[GlobalSearchLot] = []


# ── Lot Requests ─────────────────────────────────────────────────────


class LotRequestCreate(BaseModel):
    """A tech's request to add a lot of a reagent that isn't in LabAid yet, with what the
    scan and lookup found.
    """
    barcode: str
    lot_number: str | None = None
    expiration_date: date | None = None
    no_expiration_date: bool = False
    quantity: int
    storage_unit_id: UUID | None = None
    gs1_ai: dict | None = None
    enrichment_data: dict | None = None
    proposed_antibody: dict
    notes: str | None = None


class LotRequestReview(BaseModel):
    """A supervisor's corrections when approving a lot request, or the reason when rejecting it."""
    lot_number: str | None = None
    expiration_date: date | None = None
    quantity: int | None = None
    storage_unit_id: UUID | None = None
    proposed_antibody: dict | None = None
    rejection_note: str | None = None


class LotRequestOut(BaseModel):
    """A lot request with who filed and reviewed it, for the review queue."""
    id: UUID
    lab_id: UUID
    user_id: UUID
    user_full_name: str | None = None
    barcode: str
    lot_number: str | None
    expiration_date: date | None
    no_expiration_date: bool = False
    quantity: int
    storage_unit_id: UUID | None
    storage_unit_name: str | None = None
    gs1_ai: dict | None = None
    enrichment_data: dict | None = None
    proposed_antibody: dict
    notes: str | None
    status: LotRequestStatus
    reviewed_by: UUID | None
    reviewer_name: str | None = None
    reviewed_at: datetime | None
    rejection_note: str | None
    created_at: datetime

    class Config:
        from_attributes = True


# ── Reagent Orders ────────────────────────────────────────────────────────


class ReagentOrderCreate(BaseModel):
    """A new order. ``new_antibody`` adds a reagent the lab doesn't stock yet to
    inventory along with the order. ``mark_ordered`` records that it was
    already placed with the vendor (PO, vendor order #, expected date), for
    whoever is allowed to place orders. ``supply_id`` orders a supply instead,
    with ``quantity`` in its purchase packs (cases)."""
    antibody_id: UUID | None = None
    new_antibody: AntibodyCreate | None = None
    supply_id: UUID | None = None
    item_name: str | None = None
    vendor: str | None = None
    catalog_number: str | None = None
    quantity: int = Field(gt=0)
    unit_price: Decimal | None = Field(default=None, ge=0)
    cost_center: str | None = None
    notes: str | None = None
    mark_ordered: bool = False
    po_number: str | None = None
    vendor_order_number: str | None = None
    expected_date: date | None = None

    @model_validator(mode="after")
    def require_item(self):
        """An order is for exactly one thing: an existing reagent, a new reagent, a supply,
        or a free-text item.
        """
        if self.antibody_id and self.new_antibody:
            raise ValueError("Choose an existing reagent or add a new one, not both")
        if self.supply_id and (self.antibody_id or self.new_antibody):
            raise ValueError("An order is for one reagent or one supply, not both")
        if not (self.antibody_id or self.new_antibody or self.supply_id or (self.item_name and self.item_name.strip())):
            raise ValueError("Choose a reagent or add a new one")
        return self


class ReagentOrderUpdate(BaseModel):
    """Corrections to an order's details. Fields left out stay as they are."""
    antibody_id: UUID | None = None
    item_name: str | None = None
    vendor: str | None = None
    catalog_number: str | None = None
    quantity: int | None = Field(default=None, gt=0)
    unit_price: Decimal | None = Field(default=None, ge=0)
    cost_center: str | None = None
    notes: str | None = None
    po_number: str | None = None
    vendor_order_number: str | None = None
    expected_date: date | None = None


class ReagentOrderReject(BaseModel):
    """Why an order request was turned down, shown to the requester."""
    rejection_note: str


class ReagentOrderPlace(BaseModel):
    """Details recorded when an order is placed with the vendor."""
    po_number: str | None = None
    vendor_order_number: str | None = None
    expected_date: date | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)


class ReagentOrderBackorder(BaseModel):
    """The vendor's new expected date for a backordered order."""
    expected_date: date | None = None


class ReagentOrderCancel(BaseModel):
    """Why an order was cancelled."""
    cancel_note: str | None = None


class ReagentOrderReceive(BaseModel):
    """A delivery against an order: the lot it went into and how many vials arrived."""
    lot_id: UUID
    quantity: int = Field(gt=0)


class ReagentOrderDelivery(BaseModel):
    """Vials that arrived for an order, received into inventory in one step.

    Give ``lot_id`` for a lot already in inventory, or ``lot_number`` (with an
    expiration date, or ``no_expiration_date``) for a new one. ``antibody_id``
    is needed only for an older order that names an item but no antibody.
    For a supply order, ``quantity`` is in purchase packs and a lot is needed
    only when the supply tracks lots and expiry (the service checks this).
    """
    quantity: int = Field(gt=0, le=100)
    lot_id: UUID | None = None
    lot_number: str | None = None
    vendor_barcode: str | None = None
    expiration_date: date | None = None
    no_expiration_date: bool = False
    antibody_id: UUID | None = None
    storage_unit_id: UUID | None = None


class ReagentOrderDocumentOut(BaseModel):
    """A file attached to an order, such as a quote, packing slip or invoice."""
    id: UUID
    order_id: UUID
    doc_type: str
    file_name: str
    file_size: int | None = None
    content_type: str | None = None
    user_id: UUID
    uploaded_by_name: str | None = None
    created_at: datetime | None


class ReagentOrderReceiptOut(BaseModel):
    """One delivery against an order, and who received it."""
    id: UUID
    lot_id: UUID | None
    lot_number: str | None = None
    quantity: int
    received_by: UUID
    received_by_name: str | None = None
    received_at: datetime | None


class ReagentOrderOut(BaseModel):
    """An order with everyone who handled it, its deliveries and file count, for the orders
    page.

    The ``supply_*`` fields are filled for supply orders, whose quantity counts packs.
    """
    id: UUID
    lab_id: UUID
    antibody_id: UUID | None
    antibody_label: str | None = None
    supply_id: UUID | None = None
    supply_label: str | None = None
    # For supply orders: quantity counts packages of units_per_package units.
    supply_unit_name: str | None = None
    supply_package_name: str | None = None
    units_per_package: int | None = None
    item_name: str | None
    vendor: str | None
    catalog_number: str | None
    quantity: int
    quantity_received: int
    unit_price: Decimal | None
    cost_center: str | None
    notes: str | None
    status: ReagentOrderStatus
    requested_by: UUID
    requested_by_name: str | None = None
    approved_by: UUID | None
    approved_by_name: str | None = None
    approved_at: datetime | None
    rejection_note: str | None
    ordered_by: UUID | None
    ordered_by_name: str | None = None
    ordered_at: datetime | None
    po_number: str | None
    vendor_order_number: str | None
    expected_date: date | None
    received_at: datetime | None
    cancelled_at: datetime | None
    cancel_note: str | None
    created_at: datetime | None
    receipts: list[ReagentOrderReceiptOut] = []
    document_count: int = 0


# ── Cocktail Recipes ──────────────────────────────────────────────────────


class CocktailRecipeComponentBase(BaseModel):
    """One ingredient of a cocktail recipe: a reagent from inventory or a free-text item."""
    id: UUID | None = None  # present when updating an existing component
    antibody_id: UUID | None = None
    free_text_name: str | None = None
    volume_ul: int | None = None
    ordinal: int = 0


class CocktailRecipeComponentOut(CocktailRecipeComponentBase):
    """A recipe ingredient with the reagent's target and dye filled in."""
    id: UUID
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None
    free_text_name: str | None = None

    class Config:
        from_attributes = True


class CocktailRecipeCreate(BaseModel):
    """A new cocktail recipe: its ingredients, shelf life and renewal limit."""
    name: str
    description: str | None = None
    shelf_life_days: int
    max_renewals: int | None = None
    components: list[CocktailRecipeComponentBase]


class CocktailRecipeUpdate(BaseModel):
    """Changes to a recipe. Fields left out stay as they are; sending ``components`` replaces the list.
    """
    name: str | None = None
    description: str | None = None
    shelf_life_days: int | None = None
    max_renewals: int | None = None
    is_active: bool | None = None
    components: list[CocktailRecipeComponentBase] | None = None


class CocktailRecipeOut(BaseModel):
    """A cocktail recipe and its ingredients."""
    id: UUID
    lab_id: UUID
    name: str
    description: str | None
    shelf_life_days: int
    max_renewals: int | None
    is_active: bool
    components: list[CocktailRecipeComponentOut] = []
    created_at: datetime

    class Config:
        from_attributes = True


# ── Cocktail Lots ─────────────────────────────────────────────────────────


class CocktailLotSourceCreate(BaseModel):
    """Which reagent lot was used for one ingredient of a new batch."""
    component_id: UUID
    source_lot_id: UUID


class CocktailLotSourceOut(BaseModel):
    """The reagent lot used for one ingredient of a batch, for tracing."""
    id: UUID
    component_id: UUID
    source_lot_id: UUID
    source_lot_number: str | None = None
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None

    class Config:
        from_attributes = True


class CocktailLotCreate(BaseModel):
    """A newly mixed cocktail batch and the reagent lots that went into it."""
    recipe_id: UUID
    lot_number: str
    vendor_barcode: str | None = None
    preparation_date: date
    expiration_date: date | None = None  # auto-calc if not provided
    test_count: int | None = None
    sources: list[CocktailLotSourceCreate]


class CocktailLotOut(BaseModel):
    """A cocktail batch with its expiry, QC and renewal state."""
    id: UUID
    recipe_id: UUID
    lab_id: UUID
    lot_number: str
    vendor_barcode: str | None
    preparation_date: date
    expiration_date: date
    status: CocktailLotStatus
    qc_status: QCStatus
    qc_approved_by: UUID | None
    qc_approved_at: datetime | None
    created_by: UUID | None
    renewal_count: int
    last_renewed_at: datetime | None
    location_cell_id: UUID | None
    is_archived: bool
    archive_note: str | None
    test_count: int | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class CocktailLotDocumentOut(BaseModel):
    """A file attached to a cocktail batch. ``renewal_number`` ties it to the renewal it documents."""
    id: UUID
    cocktail_lot_id: UUID
    file_name: str
    file_size: int | None = None
    content_type: str | None = None
    checksum_sha256: str | None = None
    description: str | None = None
    is_qc_document: bool = False
    renewal_number: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class CocktailLotDocumentUpdate(BaseModel):
    """A new description for a batch file, or whether it counts as the batch's QC record."""
    description: str | None = None
    is_qc_document: bool | None = None


class CocktailLotWithDetails(CocktailLotOut):
    """A cocktail batch with its recipe name, sources, files and storage spot, for the cocktails page."""
    recipe_name: str | None = None
    sources: list[CocktailLotSourceOut] = []
    documents: list[CocktailLotDocumentOut] = []
    has_qc_document: bool = False
    storage_unit_name: str | None = None
    storage_cell_label: str | None = None
    created_by_name: str | None = None


class CocktailLotUpdateQC(BaseModel):
    """A QC decision on a cocktail batch."""
    qc_status: QCStatus


class CocktailLotArchiveRequest(BaseModel):
    """Why a cocktail batch is being archived, kept in the audit log."""
    note: str | None = None


class CocktailLotStoreRequest(BaseModel):
    """The storage cell to put a cocktail batch in."""
    cell_id: UUID


class CocktailRecipeWithLots(CocktailRecipeOut):
    """A recipe with its batches and how many are still in use."""
    lots: list[CocktailLotWithDetails] = []
    active_lot_count: int = 0


# ── Stripe Billing ────────────────────────────────────────────────────────


class CheckoutRequest(BaseModel):
    """Where to send the lab admin after Stripe checkout, and the plan and billing interval chosen."""
    success_url: str
    cancel_url: str
    plan_tier: str | None = None
    billing_interval: Literal["year", "month"] = "year"


class CheckoutResponse(BaseModel):
    """The Stripe checkout page to send the lab admin to."""
    url: str


class PortalRequest(BaseModel):
    """Where Stripe's billing portal should send the lab admin back to."""
    return_url: str


class PortalResponse(BaseModel):
    """The Stripe billing portal page to send the lab admin to."""
    url: str


class BillingStatusResponse(BaseModel):
    """What the Billing page shows. billed_with_lab_name is set when a site is billed with another lab."""
    billing_status: str
    trial_ends_at: datetime | None
    has_subscription: bool
    billing_email: str | None
    plan_name: str
    current_period_start: int | None = None
    current_period_end: int | None = None
    subscribed_at: int | None = None
    collection_method: str | None = None
    cancel_at_period_end: bool = False
    latest_invoice_status: str | None = None
    cancellation_reason: str | None = None
    plan_tier: str = "standard"
    billing_interval: str = "year"
    billed_with_lab_name: str | None = None
    extra_sites: list[str] = []


class UpgradePreviewResponse(BaseModel):
    """What a plan upgrade would charge today, with the credit for unused time on the current plan.
    """
    amount_due: int
    currency: str
    proration_credit: int
    proration_charge: int
    current_tier: str
    target_tier: str


class UpgradeConfirmResponse(BaseModel):
    """The outcome of a plan change, with a message to show the lab admin."""
    status: str
    message: str


class CustomerBillingInfo(BaseModel):
    """The billing contact and address Stripe holds for the lab, used on invoices."""
    billing_email: str | None = None
    business_name: str | None = None
    phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None


class InvoiceSubscriptionRequest(BaseModel):
    """A lab admin's request to pay by invoice: plan and the billing contact printed on the invoices."""
    billing_email: EmailStr | None = None
    plan_tier: str | None = None
    business_name: str | None = None
    phone: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None


class InvoiceSubscriptionResponse(BaseModel):
    """The new invoice subscription and a message for the lab admin about the emailed first invoice."""
    subscription_id: str
    message: str


class SwitchPaymentMethodRequest(BaseModel):
    """Move a card-billed lab to invoice billing from its next renewal, with the billing contact for invoices."""
    billing_email: EmailStr | None = None


class AdminSubscribeRequest(BaseModel):
    """Restart billing for a cancelled lab: the plan, and the payment if the lab already paid by check or wire."""
    plan_tier: Literal["standard", "enterprise"] = "standard"
    # Set when the lab already paid by check or wire: the first invoice is
    # recorded as paid instead of emailed.
    paid_method: Literal["check", "wire", "other"] | None = None
    paid_reference: str | None = Field(None, max_length=100)


class SupportMarkPaid(BaseModel):
    """Record a check or wire against one of the lab's open Stripe invoices."""
    invoice_id: str = Field(..., pattern=r"^in_[A-Za-z0-9]+$")
    method: Literal["check", "wire", "other"]
    reference: str = Field(..., min_length=1, max_length=100)


class SupportMoveRenewal(BaseModel):
    """The later date the lab's next renewal should move to."""
    renews_at: datetime


class SupportCancel(BaseModel):
    """Cancel at the end of the paid period or now, with the reason kept in Stripe and the audit log."""
    at_period_end: bool
    note: str = Field(..., min_length=1, max_length=300)


class SupportCredit(BaseModel):
    """Account credit in cents that Stripe takes off the lab's next invoices.

    ``request_id`` is made by the panel when the form opens, so a resent request
    is credited once while a second, deliberate credit of the same amount isn't.
    """
    amount_cents: int = Field(..., gt=0)
    note: str = Field(..., min_length=1, max_length=300)
    request_id: UUID


class SupportRefund(BaseModel):
    """Refund all or part of one of the lab's card or bank payments, in cents."""
    charge_id: str = Field(..., pattern=r"^(ch|py)_[A-Za-z0-9]+$")
    amount_cents: int = Field(..., gt=0)
    note: str = Field(..., min_length=1, max_length=300)
    request_id: UUID  # One per opened form; see SupportCredit.


class SupportSubscription(BaseModel):
    """The lab's live Stripe subscription as the billing panel shows it; dates are Unix seconds."""
    id: str
    status: str | None = None
    stripe_status: str | None = None
    free_days: bool = False
    collection_method: str | None = None
    plan_tier: str
    billing_interval: str
    current_period_start: int | None = None
    current_period_end: int | None = None
    trial_end: int | None = None
    cancel_at_period_end: bool = False
    dashboard_url: str


class SupportInvoice(BaseModel):
    """One of the lab's recent Stripe invoices; amounts in cents."""
    id: str
    number: str | None = None
    status: str | None = None
    created: int
    due_date: int | None = None
    total: int
    amount_remaining: int
    hosted_invoice_url: str | None = None
    billing_reason: str | None = None


class SupportPayment(BaseModel):
    """One of the lab's recent card or bank payments (Stripe charges); amounts in cents."""
    id: str
    created: int
    amount: int
    amount_refunded: int
    status: str
    description: str | None = None


class BillingSupportOverview(BaseModel):
    """Everything the super admin billing panel shows for one lab, read live from Stripe."""
    subscription: SupportSubscription | None = None
    credit_cents: int
    customer_dashboard_url: str
    invoices: list[SupportInvoice]
    payments: list[SupportPayment]


# ── Demo Environment ──────────────────────────────────────────────────────


class TryDemoRequest(BaseModel):
    """An email asking for a demo, and where the visitor came from."""
    email: EmailStr
    source: str = "landing_page"


class TryDemoResponse(BaseModel):
    """Whether a demo lab was given or the request was waitlisted.

    ``login_link`` and ``auto_login`` are used only where email is off (local and beta), so
    a tester can go straight in.
    """
    status: str  # "assigned" or "waitlisted"
    login_link: str | None = None
    expires_at: datetime | None = None
    message: str
    auto_login: bool = False  # True when email is not configured (local/beta)


class DemoLabOut(BaseModel):
    """A demo lab in the pool: who has it, until when, and how many times it has been reset and reused."""
    id: UUID
    name: str
    demo_status: str | None
    demo_assigned_email: str | None
    demo_expires_at: datetime | None
    demo_assigned_at: datetime | None
    demo_reset_at: datetime | None
    demo_cycle_count: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class DemoLeadOut(BaseModel):
    """A demo request, with how often the person signed in."""
    id: UUID
    email: str
    status: str
    demo_lab_id: UUID | None
    source: str | None
    created_at: datetime
    login_count: int = 0
    last_login_at: datetime | None = None

    class Config:
        from_attributes = True


class DemoLeadPage(BaseModel):
    """One page of demo requests, with counts by status. ``test_count`` counts the team's
    own test requests in the search, which are hidden unless chosen.
    """
    items: list[DemoLeadOut]
    total: int
    status_counts: dict[str, int]
    test_count: int

    class Config:
        from_attributes = True


class DemoExtendRequest(BaseModel):
    """How many hours to add to a demo."""
    hours: int = 24


class DemoResendResponse(BaseModel):
    """Whether the demo sign-in link was emailed again. The link itself is returned only
    where email is off.
    """
    login_link: str
    email_sent: bool


class DemoGetLinkResponse(BaseModel):
    """A fresh demo sign-in link for the super admin to send by hand."""
    login_link: str


# ── Admin Dashboard ──────────────────────────────────────────────────────


class AdminTrialSummary(BaseModel):
    """A lab on trial, for the super admin dashboard's trial lists."""
    lab_id: UUID
    lab_name: str
    billing_status: str
    trial_ends_at: datetime | None
    created_at: datetime
    billing_email: str | None = None


class AdminSubscriptionSummary(BaseModel):
    """A paying lab, for the super admin dashboard's subscriber and renewal lists."""
    lab_id: UUID
    lab_name: str
    billing_status: str
    billing_email: str | None = None
    current_period_end: datetime | None = None
    created_at: datetime


class AdminDashboardStats(BaseModel):
    """The super admin dashboard: counts and short lists for demos, trials and subscriptions
    that may need follow-up.
    """
    active_demos: int = 0
    demos_ending_soon: int = 0
    available_demo_labs: int = 0
    total_leads: int = 0
    recent_leads: int = 0
    active_trials: int = 0
    trials_ending_soon: int = 0
    expired_trials_not_converted: int = 0
    active_subscriptions: int = 0
    past_due_subscriptions: int = 0
    cancelled_subscriptions: int = 0
    suspended_labs: int = 0
    renewals_soon: int = 0
    rerequested_leads: list[DemoLeadOut] = []
    expiring_trials: list[AdminTrialSummary] = []
    expired_unconverted: list[AdminTrialSummary] = []
    active_subscribers_list: list[AdminSubscriptionSummary] = []
    renewals_coming_up: list[AdminSubscriptionSummary] = []


class ConversionFunnelRow(BaseModel):
    """One person's path from demo to trial to paying, matched by email."""
    email: str
    demo_date: datetime | None = None
    demo_source: str | None = None
    demo_logins: int = 0
    signup_date: datetime | None = None
    lab_name: str | None = None
    billing_status: str | None = None
    paid_date: datetime | None = None

    class Config:
        from_attributes = True


class ConversionPeriodStats(BaseModel):
    """How many demos, trials and paid sign-ups started in one week or month."""
    period: str
    demos: int = 0
    trials: int = 0
    paid: int = 0


class ConversionFunnelSummary(BaseModel):
    """Demo to trial to paid conversion, in total and by week and month, with the rows behind it."""
    total_demos: int
    converted_to_trial: int
    converted_to_paid: int
    demo_to_trial_rate: float
    trial_to_paid_rate: float
    monthly: list[ConversionPeriodStats] = []
    weekly: list[ConversionPeriodStats] = []
    rows: list[ConversionFunnelRow]



class TrialCohort(BaseModel):
    """Trials that started in one month and how they ended: converted, still in trial, or expired."""
    month: str
    started: int
    converted: int
    in_trial: int
    expired: int
    still_paying: int
    conversion_rate: float | None = None


class TrialMetrics(BaseModel):
    """Trial counts and conversion rate now, plus the monthly cohorts."""
    active: int
    ending_7d: int
    converted: int
    expired: int
    conversion_rate: float | None = None
    cohorts: list[TrialCohort]


class PlanMix(BaseModel):
    """How many labs pay for each plan and interval, and the monthly revenue from each."""
    plan_tier: str
    interval: str
    labs: int
    mrr_cents: int


class MrrTrendPoint(BaseModel):
    """Monthly recurring revenue at the end of one month, with what was gained and lost that month."""
    month: str
    mrr_cents: int
    paying_labs: int
    new_mrr_cents: int
    churned_mrr_cents: int
    new_labs: int
    churned_labs: int


class ChurnSummary(BaseModel):
    """Labs and revenue lost over the window, against labs and revenue gained."""
    window_days: int
    labs_at_start: int
    churned_labs: int
    churned_mrr_cents: int
    new_labs: int
    new_mrr_cents: int
    logo_churn_rate: float | None = None
    revenue_churn_rate: float | None = None


class CancellationReasonCount(BaseModel):
    """How many labs cancelled for one reason."""
    reason: str
    labs: int


class RevenueAtRiskBucket(BaseModel):
    """Labs in one risk group and the monthly revenue they bring in."""
    labs: int
    mrr_cents: int


class RevenueAtRisk(BaseModel):
    """Revenue from labs whose payment is overdue or that are set to cancel at renewal."""
    past_due: RevenueAtRiskBucket
    cancelling: RevenueAtRiskBucket


class UpcomingRenewal(BaseModel):
    """A lab renewing soon, what it will be charged, and whether it is set to cancel instead."""
    lab_id: UUID
    lab_name: str
    renews_at: datetime
    amount_cents: int
    interval: str | None = None
    plan_tier: str
    payment_method: str
    status: str
    will_cancel: bool


class BillingMetrics(BaseModel):
    """Revenue, trial and renewal metrics from Stripe; ``stripe_available`` is False when Stripe can't be read."""

    stripe_available: bool
    generated_at: datetime | None = None
    mrr_cents: int = 0
    arr_cents: int = 0
    paying_labs: int = 0
    arpa_cents: int = 0
    plans: list[PlanMix] = []
    trend: list[MrrTrendPoint] = []
    churn: ChurnSummary | None = None
    cancellation_reasons: list[CancellationReasonCount] = []
    at_risk: RevenueAtRisk | None = None
    trials: TrialMetrics | None = None
    renewals: list[UpcomingRenewal] = []

# ── Supplies ────────────────────────────────────────────────────────────────


class SupplyCreate(BaseModel):
    """A new general supply, such as tubes or gloves, with how it is packed and its stock rules."""
    name: str = Field(min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=100)
    vendor: str | None = Field(default=None, max_length=200)
    catalog_number: str | None = Field(default=None, max_length=100)
    barcode: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=200)
    unit_name: str = Field(default="each", min_length=1, max_length=30)
    package_name: str | None = Field(default=None, max_length=30)
    units_per_package: int = Field(default=1, ge=1)
    low_stock_threshold: int | None = Field(default=None, ge=1)
    reorder_quantity: int | None = Field(default=None, ge=1)
    max_stock: int | None = Field(default=None, ge=1)
    tracks_expiry: bool = False
    notes: str | None = None


class SupplyUpdate(BaseModel):
    """Changes to a supply. Fields left out stay as they are."""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=100)
    vendor: str | None = Field(default=None, max_length=200)
    catalog_number: str | None = Field(default=None, max_length=100)
    barcode: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=200)
    unit_name: str | None = Field(default=None, min_length=1, max_length=30)
    package_name: str | None = Field(default=None, max_length=30)
    units_per_package: int | None = Field(default=None, ge=1)
    low_stock_threshold: int | None = Field(default=None, ge=1)
    reorder_quantity: int | None = Field(default=None, ge=1)
    max_stock: int | None = Field(default=None, ge=1)
    tracks_expiry: bool | None = None
    notes: str | None = None


class SupplyBatchOut(BaseModel):
    """One received batch of a supply, with its lot and expiry when the supply tracks them."""
    id: UUID
    lot_number: str | None
    expiration_date: date | None
    quantity: int
    received_at: datetime | None
    is_expired: bool = False

    class Config:
        from_attributes = True


class SupplyOut(BaseModel):
    """A supply with its stock on hand, alerts and batches, for the supplies page.

    ``open_order`` is the status of its furthest-along open order, so a low item already on
    order isn't requested twice.
    """
    id: UUID
    name: str
    category: str | None
    vendor: str | None
    catalog_number: str | None
    barcode: str | None
    location: str | None
    unit_name: str
    package_name: str | None
    units_per_package: int
    low_stock_threshold: int | None
    reorder_quantity: int | None
    max_stock: int | None = None
    tracks_expiry: bool
    notes: str | None
    is_active: bool
    created_at: datetime | None
    on_hand: int = 0
    expired_quantity: int = 0
    is_low: bool = False
    is_over: bool = False
    last_counted_at: datetime | None = None
    # Status of the furthest-along open order for this supply, else None.
    open_order: ReagentOrderStatus | None = None
    batches: list[SupplyBatchOut] = []

    class Config:
        from_attributes = True


class SupplyReceive(BaseModel):
    """A supply delivery. ``in_packages`` means the quantity is in packs, converted with the pack size."""
    quantity: int = Field(gt=0)
    in_packages: bool = False
    lot_number: str | None = Field(default=None, max_length=100)
    expiration_date: date | None = None
    no_expiration_date: bool = False
    note: str | None = None


class SupplyUse(BaseModel):
    """Units of a supply taken for use, from a chosen batch or soonest-expiring first."""
    quantity: int = Field(default=1, gt=0)
    batch_id: UUID | None = None
    note: str | None = None


class SupplyDiscard(BaseModel):
    """Units of a supply thrown away, such as an expired batch, and why."""
    batch_id: UUID
    quantity: int | None = Field(default=None, gt=0)
    reason: str = Field(min_length=1)


class SupplyCountEntry(BaseModel):
    """One row of a supply count: units found of a supply or one of its batches."""
    supply_id: UUID
    batch_id: UUID | None = None
    counted: int = Field(ge=0)


class SupplyImportRow(BaseModel):
    """One spreadsheet row as the import would apply it."""
    row: int
    name: str | None
    action: Literal["create", "update", "unchanged"]
    changes: list[str] = []
    in_stock: int | None = None
    errors: list[str] = []


class SupplyImportResult(BaseModel):
    """What a spreadsheet import did or would do, row by row.

    ``applied`` is false for the preview, so a lab admin can check the rows before anything
    is saved.
    """
    rows: list[SupplyImportRow]
    created: int
    updated: int
    counted: int
    errors: int
    ignored_columns: list[str] = []
    applied: bool


class SupplyCount(BaseModel):
    """A supply count, saved all together, with a note for the audit log."""
    entries: list[SupplyCountEntry] = Field(min_length=1)
    note: str | None = None


class SupplyMovementOut(BaseModel):
    """One change to a supply's count, and who made it, for its history."""
    id: UUID
    kind: str
    quantity: int
    note: str | None
    lot_number: str | None
    user_name: str | None
    created_at: datetime | None


# Rebuild forward references now that all classes are defined
ScanLookupResult.model_rebuild()
