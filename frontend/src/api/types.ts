/** Shapes of the data the backend API sends and receives, shared by every page. */

export type UserRole = "super_admin" | "lab_admin" | "supervisor" | "tech" | "read_only";
export type QCStatus = "pending" | "approved" | "failed";
export type VialStatus = "sealed" | "opened" | "depleted" | "archived";
export type Designation = "ivd" | "ruo" | "asr";

export interface ReagentComponent {
  id: string;
  target: string;
  fluorochrome: string;
  clone: string | null;
  ordinal: number;
}

export interface User {
  id: string;
  lab_id: string | null;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  must_change_password: boolean;
  /** Set when this person's login lives in a sister lab of the same organization. */
  primary_user_id?: string | null;
}

/** A LabAid super admin as the Super Admins page lists them. */
export interface SuperAdmin {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  /** True until they set a password from their invite link. */
  invite_pending: boolean;
  invite_expires_at: string | null;
  created_at: string | null;
  /** Set only on an invite or resend response: whether the email went out. */
  invite_sent?: boolean | null;
  /** Dev only (console email backend). */
  set_password_link?: string | null;
}

/** One change to the super admin list. */
export interface SuperAdminHistoryEntry {
  id: string;
  action: string;
  actor_name: string;
  target_name: string;
  note: string | null;
  created_at: string | null;
}

/** A group of labs that can share people (managed by super admins). */
export interface Organization {
  id: string;
  name: string;
  lab_ids: string[];
}

/** One lab's numbers on the All labs page. */
export interface LabOverviewRow {
  lab_id: string;
  lab_name: string;
  role: UserRole;
  is_current: boolean;
  low_stock_reagents: number;
  low_stock_supplies: number;
  overstocked: number;
  expiring_lots: number;
  pending_qc: number;
  open_orders: number;
  spend_this_month: string;
  unpriced_orders_this_month: number;
}

/** A lab the signed-in person can switch to. */
export interface LabSeat {
  lab_id: string;
  lab_name: string;
  role: UserRole;
  is_current: boolean;
  /** Set when the lab only accepts SSO: switching signs in through this provider. */
  sso_provider: string | null;
}

export interface LabSettings {
  sealed_counts_only?: boolean;
  expiry_warn_days?: number;
  qc_doc_required?: boolean;
  support_access_enabled?: boolean;
  storage_enabled?: boolean;
  cocktails_enabled?: boolean;
  sso_enabled?: boolean;
  setup_complete?: boolean;
  billing_status?: BillingStatus;
  is_active?: boolean;
  trial_ends_at?: string | null;
  billing_url?: string;
  billing_email?: string;
  is_demo?: boolean;
  password_enabled?: boolean;
  cancellation_reason?: string | null;
  plan_tier?: string;
  deletion_requested_at?: string | null;
  order_approval_required?: boolean;
  flag_low_stock?: boolean;
  daily_alert_email?: boolean;
  monthly_spend_email?: boolean;
  supplies_enabled?: boolean;
  billed_with_lab_name?: string | null;
}

export type BillingStatus = "trial" | "active" | "past_due" | "cancelled" | "invoice_pending";

export type AuthProviderType = "password" | "oidc_microsoft" | "oidc_google" | "saml";

export interface AuthProvider {
  id: string;
  lab_id: string;
  provider_type: AuthProviderType;
  config: Record<string, unknown>;
  email_domain: string | null;
  is_enabled: boolean;
  created_at: string;
}

export interface Lab {
  id: string;
  name: string;
  organization_id?: string | null;
  is_active: boolean;
  /** Set by a super admin; the lab stays read-only whatever its billing says. */
  suspended_by_admin: boolean;
  billing_status: BillingStatus;
  billing_updated_at?: string | null;
  trial_ends_at: string | null;
  stripe_customer_id?: string | null;
  stripe_subscription_id?: string | null;
  billing_email?: string | null;
  current_period_end?: string | null;
  cancellation_reason?: string | null;
  plan_tier?: string;
  settings: LabSettings;
  created_at: string;
  deleted_at?: string | null;
  deletion_requested_at?: string | null;
  is_demo?: boolean;
  demo_status?: string | null;
  demo_assigned_email?: string | null;
  demo_expires_at?: string | null;
  demo_assigned_at?: string | null;
  demo_reset_at?: string | null;
  demo_cycle_count?: number;
}

/** A lab's live Stripe billing, as the super admin billing panel shows it. Amounts are in cents, dates in Unix seconds. */
export interface BillingSupportOverview {
  subscription: {
    id: string;
    status: string | null;
    stripe_status: string | null;
    /** Free days given to a paid plan to push its renewal later (Stripe calls them a trial). */
    free_days: boolean;
    collection_method: string | null;
    plan_tier: string;
    billing_interval: string;
    current_period_start: number | null;
    current_period_end: number | null;
    trial_end: number | null;
    cancel_at_period_end: boolean;
    dashboard_url: string;
  } | null;
  credit_cents: number;
  customer_dashboard_url: string;
  invoices: {
    id: string;
    number: string | null;
    status: string | null;
    created: number;
    due_date: number | null;
    total: number;
    amount_remaining: number;
    hosted_invoice_url: string | null;
    billing_reason: string | null;
  }[];
  payments: {
    id: string;
    created: number;
    amount: number;
    amount_refunded: number;
    status: string;
    description: string | null;
  }[];
}

// ── Demo Environment ─────────────────────────────────────────────────────

export interface DemoLab {
  id: string;
  name: string;
  demo_status: string | null;
  demo_assigned_email: string | null;
  demo_expires_at: string | null;
  demo_assigned_at: string | null;
  demo_reset_at: string | null;
  demo_cycle_count: number;
  created_at: string;
}

export interface DemoLead {
  id: string;
  email: string;
  status: string;
  demo_lab_id: string | null;
  source: string | null;
  created_at: string;
  login_count: number;
  last_login_at: string | null;
}

export interface DemoLeadPage {
  items: DemoLead[];
  total: number;
  status_counts: Record<string, number>;
  test_count: number;
}

export interface AdminTrialSummary {
  lab_id: string;
  lab_name: string;
  billing_status: string;
  trial_ends_at: string | null;
  created_at: string;
  billing_email: string | null;
}

export interface AdminSubscriptionSummary {
  lab_id: string;
  lab_name: string;
  billing_status: string;
  billing_email: string | null;
  current_period_end: string | null;
  created_at: string;
}

export interface AdminDashboardStats {
  active_demos: number;
  demos_ending_soon: number;
  available_demo_labs: number;
  total_leads: number;
  recent_leads: number;
  active_trials: number;
  trials_ending_soon: number;
  expired_trials_not_converted: number;
  active_subscriptions: number;
  past_due_subscriptions: number;
  cancelled_subscriptions: number;
  suspended_labs: number;
  renewals_soon: number;
  rerequested_leads: DemoLead[];
  expiring_trials: AdminTrialSummary[];
  expired_unconverted: AdminTrialSummary[];
  active_subscribers_list: AdminSubscriptionSummary[];
  renewals_coming_up: AdminSubscriptionSummary[];
}

export interface Fluorochrome {
  id: string;
  lab_id: string;
  name: string;
  color: string;
}

export interface Antibody {
  id: string;
  lab_id: string;
  target: string | null;
  fluorochrome: string | null;
  clone: string | null;
  vendor: string | null;
  catalog_number: string | null;
  designation: Designation;
  name: string | null;
  short_code: string | null;
  color: string | null;
  components: ReagentComponent[];
  stability_days: number | null;
  low_stock_threshold: number | null;
  approved_low_threshold: number | null;
  reorder_quantity: number | null;
  /** Usable sealed vials above this are overstock; null when the lab hasn't set one. */
  max_stock: number | null;
  is_active: boolean;
  created_at: string;
}

export interface VialCounts {
  sealed: number;
  opened: number;
  depleted: number;
  total: number;
}

export interface Lot {
  id: string;
  antibody_id: string;
  lab_id: string;
  lot_number: string;
  vendor_barcode: string | null;
  gs1_ai: Record<string, string> | null;
  expiration_date: string | null;
  qc_status: QCStatus;
  qc_approved_by: string | null;
  qc_approved_at: string | null;
  is_archived: boolean;
  archive_note: string | null;
  created_at: string;
  vial_counts?: VialCounts;
  antibody_target?: string | null;
  antibody_fluorochrome?: string | null;
  documents?: LotDocument[];
  has_qc_document?: boolean;
  storage_locations?: LotStorageLocation[];
  has_temp_storage?: boolean;
  is_split?: boolean;
}

export interface LotDocument {
  id: string;
  lot_id: string;
  file_name: string;
  description: string | null;
  is_qc_document: boolean;
  created_at: string;
}

export interface Vial {
  id: string;
  lot_id: string;
  lab_id: string;
  status: VialStatus;
  location_cell_id: string | null;
  received_at: string;
  opened_at: string | null;
  opened_by: string | null;
  open_expiration: string | null;
  depleted_at: string | null;
  depleted_by: string | null;
}

export interface StorageUnit {
  id: string;
  lab_id: string;
  name: string;
  rows: number;
  cols: number;
  temperature: string | null;
  is_active: boolean;
  is_temporary: boolean;
  created_at: string;
}

export interface LotStorageLocation {
  unit_id: string;
  unit_name: string;
  is_temporary: boolean;
  vial_count: number;
}

export interface VialSummary {
  id: string;
  lot_id: string;
  antibody_id: string | null;
  status: VialStatus;
  lot_number: string | null;
  expiration_date: string | null;
  antibody_target: string | null;
  antibody_fluorochrome: string | null;
  antibody_name: string | null;
  antibody_short_code: string | null;
  color: string | null;
  qc_status: QCStatus | null;
}

export interface StorageCell {
  id: string;
  storage_unit_id: string;
  row: number;
  col: number;
  label: string | null;
  vial_id: string | null;
  vial: VialSummary | null;
}

export interface StorageGrid {
  unit: StorageUnit;
  cells: StorageCell[];
}

export interface OlderLotSummary {
  id: string;
  lot_number: string;
  vendor_barcode: string | null;
  created_at: string;
  sealed_count: number;
  storage_summary: string;
}

export interface ScanLookupResult {
  lot?: Lot;
  antibody?: Antibody;
  vials: Vial[];
  opened_vials: Vial[];
  storage_grids: StorageGrid[];
  qc_warning: string | null;
  older_lots?: OlderLotSummary[];
  is_current_lot?: boolean;
  is_cocktail?: boolean;
  cocktail_lot?: CocktailLot;
  cocktail_recipe?: CocktailRecipe;
  older_cocktail_lots?: OlderCocktailLotSummary[];
}

export interface GUDIDDevice {
  brand_name: string;
  company_name: string;
  catalog_number: string;
  description: string;
}

export interface ScanEnrichResult {
  parsed: boolean;
  format?: "gs1" | "sysmex";
  gtin: string | null;
  lot_number: string | null;
  expiration_date: string | null;
  serial: string | null;
  catalog_number: string | null;
  vendor: string | null;
  all_ais: Record<string, string> | null;
  gudid_devices: GUDIDDevice[];
  suggested_designation: string | null;
  warnings: string[];

  // Shared catalog fields (populated for Sysmex barcodes)
  target?: string;
  fluorochrome?: string;
  clone?: string;
  target_normalized?: string;
  fluorochrome_normalized?: string;
  product_name?: string;

  // Confidence indicators
  catalog_use_count?: number;
  catalog_conflict_count?: number;
  from_shared_catalog?: boolean;

  // Variations entered by other labs (for suggestions UI)
  fluorochrome_variations?: string[];

  // Vendor suggestion (fuzzy match when vendor doesn't match exactly)
  vendor_suggestion?: string;
}

export type ScanIntent = "open" | "receive" | "deplete" | "store_open" | "view_storage" | "move" | null;

export interface LotSummary {
  id: string;
  lot_number: string;
  vendor_barcode: string | null;
  expiration_date: string | null;
  qc_status: QCStatus;
  vial_counts: VialCounts;
  is_archived: boolean;
  created_at: string | null;
}

export interface StorageLocation {
  unit_id: string;
  unit_name: string;
  temperature: string | null;
  vial_ids: string[];
}

export interface TempStorageSummaryItem {
  lot_id: string;
  lot_number: string;
  vendor_barcode: string | null;
  antibody_target: string | null;
  antibody_fluorochrome: string | null;
  antibody_name: string | null;
  vial_count: number;
  vial_ids: string[];
}

export interface TempStorageSummary {
  total_vials: number;
  unit_id: string | null;
  lots: TempStorageSummaryItem[];
}

export interface VialMoveResult {
  moved_count: number;
  vials: Vial[];
}

export interface AntibodySearchResult {
  antibody: Antibody;
  lots: LotSummary[];
  total_vial_counts: VialCounts;
  storage_locations: StorageLocation[];
}

export type TicketStatus = "open" | "in_progress" | "resolved" | "closed";

export interface TicketReply {
  id: string;
  ticket_id: string;
  user_id: string;
  user_name: string;
  message: string;
  created_at: string;
}

export interface SupportTicket {
  id: string;
  lab_id: string;
  user_id: string;
  user_name: string;
  lab_name: string;
  subject: string;
  message: string;
  status: TicketStatus;
  created_at: string;
  updated_at: string;
  replies: TicketReply[];
}

export interface AuditLogEntry {
  id: string;
  lab_id: string;
  user_id: string;
  user_full_name: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  entity_label: string | null;
  lot_id: string | null;
  antibody_id: string | null;
  cocktail_recipe_id: string | null;
  cocktail_lot_id: string | null;
  is_support_action: boolean;
  before_state: string | null;
  after_state: string | null;
  note: string | null;
  created_at: string;
}

export interface AuditLogRange {
  min_created_at: string | null;
  max_created_at: string | null;
}

export interface GlobalSearchLab {
  id: string;
  name: string;
  is_active: boolean;
}

export interface GlobalSearchAntibody {
  id: string;
  lab_id: string;
  lab_name: string;
  target: string | null;
  fluorochrome: string | null;
  clone: string | null;
  vendor: string | null;
  catalog_number: string | null;
  designation: Designation;
  name: string | null;
  short_code: string | null;
  color: string | null;
  components: ReagentComponent[];
}

export interface GlobalSearchLot {
  id: string;
  lab_id: string;
  lab_name: string;
  lot_number: string;
  antibody_target: string | null;
  antibody_fluorochrome: string | null;
  /** An IVD kit's product name; kits have no target or fluorochrome. */
  antibody_name: string | null;
  qc_status: QCStatus;
  vendor_barcode: string | null;
}

export interface GlobalSearchResult {
  labs: GlobalSearchLab[];
  antibodies: GlobalSearchAntibody[];
  lots: GlobalSearchLot[];
}

export type LotRequestStatus = "pending" | "approved" | "rejected";

export interface LotRequest {
  id: string;
  lab_id: string;
  user_id: string;
  user_full_name: string | null;
  barcode: string;
  lot_number: string | null;
  expiration_date: string | null;
  /** The submitter ticked "No expiry printed". */
  no_expiration_date: boolean;
  quantity: number;
  storage_unit_id: string | null;
  storage_unit_name: string | null;
  gs1_ai: Record<string, string> | null;
  enrichment_data: Record<string, unknown> | null;
  proposed_antibody: Record<string, unknown>;
  notes: string | null;
  status: LotRequestStatus;
  reviewed_by: string | null;
  reviewer_name: string | null;
  reviewed_at: string | null;
  rejection_note: string | null;
  created_at: string;
}

// ── Reagent Orders ────────────────────────────────────────────────────────

export type ReagentOrderStatus =
  | "requested"
  | "approved"
  | "rejected"
  | "ordered"
  | "backordered"
  | "received"
  | "cancelled";

export interface ReagentOrderReceipt {
  id: string;
  /** Null for a supply delivery; lot_number then names the supply lot, if it tracks lots. */
  lot_id: string | null;
  lot_number: string | null;
  quantity: number;
  received_by: string;
  received_by_name: string | null;
  received_at: string | null;
}

export type OrderDocType = "packing_slip" | "invoice" | "coa" | "quote" | "other";

export interface ReagentOrderDocument {
  id: string;
  order_id: string;
  doc_type: OrderDocType;
  file_name: string;
  file_size: number | null;
  content_type: string | null;
  user_id: string;
  uploaded_by_name: string | null;
  created_at: string | null;
}

export interface ReagentOrder {
  id: string;
  lab_id: string;
  antibody_id: string | null;
  antibody_label: string | null;
  /** Set on an order for a general supply (gloves, tips) instead of a reagent. */
  supply_id: string | null;
  supply_label: string | null;
  supply_unit_name: string | null;
  supply_package_name: string | null;
  /** Units per pack when the supply is bought by the pack, fixed when the order was made. */
  units_per_package: number | null;
  item_name: string | null;
  vendor: string | null;
  catalog_number: string | null;
  quantity: number;
  quantity_received: number;
  unit_price: string | null;
  cost_center: string | null;
  notes: string | null;
  status: ReagentOrderStatus;
  requested_by: string;
  requested_by_name: string | null;
  approved_by: string | null;
  approved_by_name: string | null;
  approved_at: string | null;
  rejection_note: string | null;
  ordered_by: string | null;
  ordered_by_name: string | null;
  ordered_at: string | null;
  po_number: string | null;
  vendor_order_number: string | null;
  expected_date: string | null;
  received_at: string | null;
  cancelled_at: string | null;
  cancel_note: string | null;
  created_at: string | null;
  receipts: ReagentOrderReceipt[];
  document_count: number;
}

// ── Cocktail Tracking ─────────────────────────────────────────────────────

export type CocktailLotStatus = "active" | "depleted" | "archived";

export interface CocktailRecipeComponent {
  id: string;
  antibody_id: string | null;
  antibody_target: string | null;
  antibody_fluorochrome: string | null;
  free_text_name: string | null;
  volume_ul: number | null;
  ordinal: number;
}

export interface CocktailRecipe {
  id: string;
  lab_id: string;
  name: string;
  description: string | null;
  shelf_life_days: number;
  max_renewals: number | null;
  is_active: boolean;
  components: CocktailRecipeComponent[];
  created_at: string;
}

export interface CocktailLotSource {
  id: string;
  component_id: string;
  source_lot_id: string;
  source_lot_number: string | null;
  antibody_target: string | null;
  antibody_fluorochrome: string | null;
}

export interface CocktailLotDocument {
  id: string;
  cocktail_lot_id: string;
  file_name: string;
  description: string | null;
  is_qc_document: boolean;
  renewal_number: number;
  created_at: string;
}

export interface CocktailLot {
  id: string;
  recipe_id: string;
  lab_id: string;
  lot_number: string;
  vendor_barcode: string | null;
  preparation_date: string;
  expiration_date: string;
  status: CocktailLotStatus;
  qc_status: QCStatus;
  qc_approved_by: string | null;
  qc_approved_at: string | null;
  created_by: string | null;
  renewal_count: number;
  last_renewed_at: string | null;
  location_cell_id: string | null;
  is_archived: boolean;
  archive_note: string | null;
  test_count?: number | null;
  created_at: string;
  recipe_name?: string;
  sources?: CocktailLotSource[];
  documents?: CocktailLotDocument[];
  has_qc_document?: boolean;
  storage_unit_name?: string | null;
  storage_cell_label?: string | null;
  created_by_name?: string | null;
}

export interface OlderCocktailLotSummary {
  id: string;
  lot_number: string;
  preparation_date: string;
  expiration_date: string;
  qc_status: string;
  renewal_count: number;
  test_count?: number | null;
}

export interface CocktailRecipeWithLots extends CocktailRecipe {
  lots: CocktailLot[];
  active_lot_count: number;
}

// ── Supplies ────────────────────────────────────────────────────────────────

/** Units of a supply on the shelf; expiry-tracked supplies have one per lot. */
export interface SupplyBatch {
  id: string;
  lot_number: string | null;
  expiration_date: string | null;
  quantity: number;
  received_at: string | null;
  is_expired: boolean;
}

/** A non-antibody item the lab stocks, counted in `unit_name` and bought by `package_name`. */
export interface Supply {
  id: string;
  name: string;
  category: string | null;
  vendor: string | null;
  catalog_number: string | null;
  barcode: string | null;
  location: string | null;
  unit_name: string;
  package_name: string | null;
  units_per_package: number;
  low_stock_threshold: number | null;
  reorder_quantity: number | null;
  /** Units on hand above this are overstock; null when the lab hasn't set one. */
  max_stock: number | null;
  tracks_expiry: boolean;
  notes: string | null;
  is_active: boolean;
  created_at: string | null;
  on_hand: number;
  expired_quantity: number;
  is_low: boolean;
  is_over: boolean;
  last_counted_at: string | null;
  batches: SupplyBatch[];
  /** Status of the furthest-along open order for this supply, if any. */
  open_order: ReagentOrderStatus | null;
}

export interface SupplyImportRow {
  row: number;
  name: string | null;
  action: "create" | "update" | "unchanged";
  /** Column headings this row changes on an existing supply. */
  changes: string[];
  in_stock: number | null;
  errors: string[];
}

export interface SupplyImportResult {
  rows: SupplyImportRow[];
  created: number;
  updated: number;
  counted: number;
  errors: number;
  ignored_columns: string[];
  applied: boolean;
}

export type SupplyMovementKind = "received" | "used" | "counted" | "discarded";

export interface SupplyMovement {
  id: string;
  kind: SupplyMovementKind;
  quantity: number;
  note: string | null;
  lot_number: string | null;
  user_name: string | null;
  created_at: string | null;
}
