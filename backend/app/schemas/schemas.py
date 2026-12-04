"""Pydantic request and response shapes for the API."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.models.models import AuthProviderType, CocktailLotStatus, Designation, LotRequestStatus, QCStatus, ReagentOrderStatus, TicketStatus, UserRole, VialStatus


# ── Auth ───────────────────────────────────────────────────────────────────


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ImpersonateRequest(BaseModel):
    lab_id: UUID


class ImpersonateResponse(BaseModel):
    token: str
    lab_id: UUID
    lab_name: str


class UserOut(BaseModel):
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
    email: EmailStr
    full_name: str
    role: UserRole = UserRole.TECH


class UserCreateResponse(UserOut):
    invite_sent: bool
    set_password_link: str | None = None
    # True when the person already had a login in a sister lab and was given
    # a seat here instead of an invite.
    joined_existing_account: bool = False


class LabSeatOut(BaseModel):
    """A lab the signed-in person can switch to."""
    lab_id: UUID
    lab_name: str
    role: UserRole
    is_current: bool
    # Set when the lab only accepts SSO: switching goes through this provider.
    sso_provider: str | None = None


class SwitchLabRequest(BaseModel):
    lab_id: UUID


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class OrganizationOut(BaseModel):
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
    current_password: str | None = None
    new_password: str


class ResetPasswordResponse(BaseModel):
    email_sent: bool
    set_password_link: str | None = None


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class AcceptInviteRequest(BaseModel):
    token: str
    password: str


class SignupRequest(BaseModel):
    email: EmailStr
    password: str
    full_name: str
    lab_name: str


class UserUpdateRequest(BaseModel):
    email: EmailStr | None = None
    is_active: bool | None = None


class RoleUpdateRequest(BaseModel):
    role: UserRole


# ── Auth Providers ─────────────────────────────────────────────────────────


class AuthProviderCreate(BaseModel):
    lab_id: UUID
    provider_type: AuthProviderType
    config: dict = {}
    email_domain: str | None = None
    is_enabled: bool = True


class AuthProviderUpdate(BaseModel):
    config: dict | None = None
    email_domain: str | None = None
    is_enabled: bool | None = None


class AuthProviderOut(BaseModel):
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
    email: EmailStr


class DiscoverResponse(BaseModel):
    """Which sign-in methods (password, SSO providers) the email's lab offers, for the two-step login."""
    providers: list[str]


# ── Lab ────────────────────────────────────────────────────────────────────


class LabCreate(BaseModel):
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
    billing_status: str  # trial, active, past_due, cancelled


class TrialEndsAtUpdate(BaseModel):
    trial_ends_at: datetime | None


class LabRename(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class LabSettingsUpdate(BaseModel):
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
    email: EmailStr
    password: str
    full_name: str


# ── Fluorochrome ───────────────────────────────────────────────────────────


class FluorochromeCreate(BaseModel):
    name: str
    color: str


class FluorochromeUpdate(BaseModel):
    color: str


class FluorochromeOut(BaseModel):
    id: UUID
    lab_id: UUID
    name: str
    color: str

    class Config:
        from_attributes = True


# ── Reagent Components ─────────────────────────────────────────────────────


class ReagentComponentBase(BaseModel):
    target: str
    fluorochrome: str
    clone: str | None = None
    ordinal: int = 0


class ReagentComponentOut(ReagentComponentBase):
    id: UUID

    class Config:
        from_attributes = True


# ── Antibody ───────────────────────────────────────────────────────────────


class AntibodyCreate(BaseModel):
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
    note: str | None = None


class AntibodyOut(BaseModel):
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
    note: str | None = None


class LotOut(BaseModel):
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
    sealed: int = 0
    opened: int = 0
    depleted: int = 0
    total: int = 0


class LotDocumentOut(BaseModel):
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
    description: str | None = None
    is_qc_document: bool | None = None


class LotStorageLocation(BaseModel):
    unit_id: UUID
    unit_name: str
    is_temporary: bool = False
    vial_count: int


class LotWithCounts(LotOut):
    vial_counts: VialCounts = VialCounts()
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None
    documents: list[LotDocumentOut] = []
    has_qc_document: bool = False
    storage_locations: list[LotStorageLocation] = []
    has_temp_storage: bool = False
    is_split: bool = False  # True when vials are in multiple containers


class LotUpdate(BaseModel):
    lot_number: str | None = None
    vendor_barcode: str | None = None
    expiration_date: date | None = None
    # Required to change the lot number or expiration date of a QC-approved lot; kept in the audit note.
    reason: str | None = Field(None, max_length=500)


class StockCountEntry(BaseModel):
    lot_id: UUID
    # The unit the vials were counted in; None for vials with no storage location.
    storage_unit_id: UUID | None = None
    counted: int = Field(ge=0, le=1000)


class StockCountRequest(BaseModel):
    entries: list[StockCountEntry] = Field(min_length=1, max_length=2000)
    note: str | None = Field(None, max_length=500)


class StockCountResult(BaseModel):
    counted: int
    changed: int
    # Extra vials that didn't fit in their unit and went to temporary storage
    to_temporary: int = 0


class LotUpdateQC(BaseModel):
    qc_status: QCStatus
    # Why the lot passed or failed, kept in the audit log. Required to fail a lot.
    note: str | None = Field(None, max_length=1000)


# ── Antibody Search ───────────────────────────────────────────────────────


class LotSummary(BaseModel):
    id: UUID
    lot_number: str
    vendor_barcode: str | None = None
    expiration_date: date | None
    qc_status: QCStatus
    vial_counts: VialCounts = VialCounts()
    is_archived: bool = False
    created_at: datetime | None = None


class StorageLocation(BaseModel):
    unit_id: UUID
    unit_name: str
    temperature: str | None
    vial_ids: list[UUID]


class AntibodySearchResult(BaseModel):
    antibody: AntibodyOut
    lots: list[LotSummary]
    total_vial_counts: VialCounts = VialCounts()
    storage_locations: list[StorageLocation]


# ── Vial ───────────────────────────────────────────────────────────────────


class VialIntakeRequest(BaseModel):
    lot_id: UUID
    quantity: int
    storage_unit_id: UUID | None = None  # optionally assign to storage


class VialOut(BaseModel):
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
    cell_id: UUID  # user must click the specific cell
    # Why a lot that hasn't passed QC is being opened; required with force on a pending lot
    qc_override_reason: str | None = Field(None, max_length=500)


class BulkOpenRequest(BaseModel):
    cell_ids: list[UUID]
    force: bool = False
    qc_override_reason: str | None = Field(None, max_length=500)
    skip_older_lot_note: str | None = None


class BulkDepleteRequest(BaseModel):
    vial_ids: list[UUID]


class VialCorrectionRequest(BaseModel):
    note: str  # reason for correction


class VialMoveRequest(BaseModel):
    vial_ids: list[UUID]
    target_unit_id: UUID
    start_cell_id: UUID | None = None  # Optional: specify starting cell, otherwise auto-assign
    target_cell_ids: list[UUID] | None = None  # Optional: place vials into exactly these cells


class VialMoveResult(BaseModel):
    moved_count: int
    vials: list["VialOut"]


# ── Storage ────────────────────────────────────────────────────────────────


class StorageUnitCreate(BaseModel):
    name: str
    rows: int
    cols: int
    temperature: str | None = None


class StorageUnitOut(BaseModel):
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
    unit: StorageUnitOut
    cells: list[StorageCellOut]


# ── Scan / Identify ───────────────────────────────────────────────────────


class ScanLookupRequest(BaseModel):
    barcode: str


class OlderLotSummary(BaseModel):
    id: UUID
    lot_number: str
    vendor_barcode: str | None
    created_at: datetime
    sealed_count: int
    storage_summary: str

    class Config:
        from_attributes = True


class OlderCocktailLotSummary(BaseModel):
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
    barcode: str


class GUDIDDevice(BaseModel):
    brand_name: str
    company_name: str
    catalog_number: str
    description: str


class ScanEnrichResult(BaseModel):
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
    cell_id: UUID


# ── Audit ──────────────────────────────────────────────────────────────────


class AuditLogOut(BaseModel):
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
    min_created_at: datetime | None = None
    max_created_at: datetime | None = None


# ── Support Tickets ──────────────────────────────────────────────────


class TicketCreate(BaseModel):
    subject: str
    message: str


class TicketReplyCreate(BaseModel):
    message: str


class TicketUpdateStatus(BaseModel):
    status: TicketStatus


class TicketReplyOut(BaseModel):
    id: UUID
    ticket_id: UUID
    user_id: UUID
    user_name: str
    message: str
    created_at: datetime


class TicketOut(BaseModel):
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
    id: UUID
    name: str
    is_active: bool


class GlobalSearchAntibody(BaseModel):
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
    id: UUID
    lab_id: UUID
    lab_name: str
    lot_number: str
    antibody_target: str | None
    antibody_fluorochrome: str | None
    qc_status: QCStatus
    vendor_barcode: str | None


class GlobalSearchResult(BaseModel):
    labs: list[GlobalSearchLab] = []
    antibodies: list[GlobalSearchAntibody] = []
    lots: list[GlobalSearchLot] = []


# ── Lot Requests ─────────────────────────────────────────────────────


class LotRequestCreate(BaseModel):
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
    lot_number: str | None = None
    expiration_date: date | None = None
    quantity: int | None = None
    storage_unit_id: UUID | None = None
    proposed_antibody: dict | None = None
    rejection_note: str | None = None


class LotRequestOut(BaseModel):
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
        if self.antibody_id and self.new_antibody:
            raise ValueError("Choose an existing reagent or add a new one, not both")
        if self.supply_id and (self.antibody_id or self.new_antibody):
            raise ValueError("An order is for one reagent or one supply, not both")
        if not (self.antibody_id or self.new_antibody or self.supply_id or (self.item_name and self.item_name.strip())):
            raise ValueError("Choose a reagent or add a new one")
        return self


class ReagentOrderUpdate(BaseModel):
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
    rejection_note: str


class ReagentOrderPlace(BaseModel):
    po_number: str | None = None
    vendor_order_number: str | None = None
    expected_date: date | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)


class ReagentOrderBackorder(BaseModel):
    expected_date: date | None = None


class ReagentOrderCancel(BaseModel):
    cancel_note: str | None = None


class ReagentOrderReceive(BaseModel):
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
    id: UUID
    lot_id: UUID | None
    lot_number: str | None = None
    quantity: int
    received_by: UUID
    received_by_name: str | None = None
    received_at: datetime | None


class ReagentOrderOut(BaseModel):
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
    id: UUID | None = None  # present when updating an existing component
    antibody_id: UUID | None = None
    free_text_name: str | None = None
    volume_ul: int | None = None
    ordinal: int = 0


class CocktailRecipeComponentOut(CocktailRecipeComponentBase):
    id: UUID
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None
    free_text_name: str | None = None

    class Config:
        from_attributes = True


class CocktailRecipeCreate(BaseModel):
    name: str
    description: str | None = None
    shelf_life_days: int
    max_renewals: int | None = None
    components: list[CocktailRecipeComponentBase]


class CocktailRecipeUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    shelf_life_days: int | None = None
    max_renewals: int | None = None
    is_active: bool | None = None
    components: list[CocktailRecipeComponentBase] | None = None


class CocktailRecipeOut(BaseModel):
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
    component_id: UUID
    source_lot_id: UUID


class CocktailLotSourceOut(BaseModel):
    id: UUID
    component_id: UUID
    source_lot_id: UUID
    source_lot_number: str | None = None
    antibody_target: str | None = None
    antibody_fluorochrome: str | None = None

    class Config:
        from_attributes = True


class CocktailLotCreate(BaseModel):
    recipe_id: UUID
    lot_number: str
    vendor_barcode: str | None = None
    preparation_date: date
    expiration_date: date | None = None  # auto-calc if not provided
    test_count: int | None = None
    sources: list[CocktailLotSourceCreate]


class CocktailLotOut(BaseModel):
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
    description: str | None = None
    is_qc_document: bool | None = None


class CocktailLotWithDetails(CocktailLotOut):
    recipe_name: str | None = None
    sources: list[CocktailLotSourceOut] = []
    documents: list[CocktailLotDocumentOut] = []
    has_qc_document: bool = False
    storage_unit_name: str | None = None
    storage_cell_label: str | None = None
    created_by_name: str | None = None


class CocktailLotUpdateQC(BaseModel):
    qc_status: QCStatus


class CocktailLotArchiveRequest(BaseModel):
    note: str | None = None


class CocktailLotStoreRequest(BaseModel):
    cell_id: UUID


class CocktailRecipeWithLots(CocktailRecipeOut):
    lots: list[CocktailLotWithDetails] = []
    active_lot_count: int = 0


# ── Stripe Billing ────────────────────────────────────────────────────────


class CheckoutRequest(BaseModel):
    success_url: str
    cancel_url: str
    plan_tier: str | None = None
    billing_interval: Literal["year", "month"] = "year"


class CheckoutResponse(BaseModel):
    url: str


class PortalRequest(BaseModel):
    return_url: str


class PortalResponse(BaseModel):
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
    amount_due: int
    currency: str
    proration_credit: int
    proration_charge: int
    current_tier: str
    target_tier: str


class UpgradeConfirmResponse(BaseModel):
    status: str
    message: str


class CustomerBillingInfo(BaseModel):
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
    email: EmailStr
    source: str = "landing_page"


class TryDemoResponse(BaseModel):
    status: str  # "assigned" or "waitlisted"
    login_link: str | None = None
    expires_at: datetime | None = None
    message: str
    auto_login: bool = False  # True when email is not configured (local/beta)


class DemoLabOut(BaseModel):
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
    items: list[DemoLeadOut]
    total: int
    status_counts: dict[str, int]
    test_count: int

    class Config:
        from_attributes = True


class DemoExtendRequest(BaseModel):
    hours: int = 24


class DemoResendResponse(BaseModel):
    login_link: str
    email_sent: bool


class DemoGetLinkResponse(BaseModel):
    login_link: str


# ── Admin Dashboard ──────────────────────────────────────────────────────


class AdminTrialSummary(BaseModel):
    lab_id: UUID
    lab_name: str
    billing_status: str
    trial_ends_at: datetime | None
    created_at: datetime
    billing_email: str | None = None


class AdminSubscriptionSummary(BaseModel):
    lab_id: UUID
    lab_name: str
    billing_status: str
    billing_email: str | None = None
    current_period_end: datetime | None = None
    created_at: datetime


class AdminDashboardStats(BaseModel):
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
    period: str
    demos: int = 0
    trials: int = 0
    paid: int = 0


class ConversionFunnelSummary(BaseModel):
    total_demos: int
    converted_to_trial: int
    converted_to_paid: int
    demo_to_trial_rate: float
    trial_to_paid_rate: float
    monthly: list[ConversionPeriodStats] = []
    weekly: list[ConversionPeriodStats] = []
    rows: list[ConversionFunnelRow]



class TrialCohort(BaseModel):
    month: str
    started: int
    converted: int
    in_trial: int
    expired: int
    still_paying: int
    conversion_rate: float | None = None


class TrialMetrics(BaseModel):
    active: int
    ending_7d: int
    converted: int
    expired: int
    conversion_rate: float | None = None
    cohorts: list[TrialCohort]


class PlanMix(BaseModel):
    plan_tier: str
    interval: str
    labs: int
    mrr_cents: int


class MrrTrendPoint(BaseModel):
    month: str
    mrr_cents: int
    paying_labs: int
    new_mrr_cents: int
    churned_mrr_cents: int
    new_labs: int
    churned_labs: int


class ChurnSummary(BaseModel):
    window_days: int
    labs_at_start: int
    churned_labs: int
    churned_mrr_cents: int
    new_labs: int
    new_mrr_cents: int
    logo_churn_rate: float | None = None
    revenue_churn_rate: float | None = None


class CancellationReasonCount(BaseModel):
    reason: str
    labs: int


class RevenueAtRiskBucket(BaseModel):
    labs: int
    mrr_cents: int


class RevenueAtRisk(BaseModel):
    past_due: RevenueAtRiskBucket
    cancelling: RevenueAtRiskBucket


class UpcomingRenewal(BaseModel):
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
    id: UUID
    lot_number: str | None
    expiration_date: date | None
    quantity: int
    received_at: datetime | None
    is_expired: bool = False

    class Config:
        from_attributes = True


class SupplyOut(BaseModel):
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
    quantity: int = Field(gt=0)
    in_packages: bool = False
    lot_number: str | None = Field(default=None, max_length=100)
    expiration_date: date | None = None
    no_expiration_date: bool = False
    note: str | None = None


class SupplyUse(BaseModel):
    quantity: int = Field(default=1, gt=0)
    batch_id: UUID | None = None
    note: str | None = None


class SupplyDiscard(BaseModel):
    batch_id: UUID
    quantity: int | None = Field(default=None, gt=0)
    reason: str = Field(min_length=1)


class SupplyCountEntry(BaseModel):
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
    rows: list[SupplyImportRow]
    created: int
    updated: int
    counted: int
    errors: int
    ignored_columns: list[str] = []
    applied: bool


class SupplyCount(BaseModel):
    entries: list[SupplyCountEntry] = Field(min_length=1)
    note: str | None = None


class SupplyMovementOut(BaseModel):
    id: UUID
    kind: str
    quantity: int
    note: str | None
    lot_number: str | None
    user_name: str | None
    created_at: datetime | None


# Rebuild forward references now that all classes are defined
ScanLookupResult.model_rebuild()
