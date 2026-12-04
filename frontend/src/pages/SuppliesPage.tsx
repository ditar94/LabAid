/** Supplies page: general lab supplies (gloves, tips, tubes) with stock levels, as opposed to reagents. */

import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Boxes } from "lucide-react";
import api from "../api/client";
import type { ReagentOrder, Supply, SupplyBatch } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import EmptyState from "../components/EmptyState";
import OrderFormModal from "../components/OrderFormModal";
import ReceiveOrderModal from "../components/ReceiveOrderModal";
import StockSummary from "../components/StockSummary";
import SupplyImportModal from "../components/SupplyImportModal";
import {
  SupplyDetailModal,
  SupplyFormModal,
  SupplyStockModal,
  type StockAction,
} from "../components/SupplyModals";
import { downloadFile } from "../utils/download";
import { errorDetail } from "../utils/supplies";
import { pluralize } from "../utils/stock";
import { ORDER_STATUS_BADGE, isReceivableOrder, isReceivableStatus, orderStatusHint, orderStatusLabel } from "../utils/orders";

/** Unique non-empty values, alphabetical. */
function distinctSorted(values: (string | null)[]): string[] {
  return [...new Set(values.filter((v): v is string => !!v))].sort((a, b) => a.localeCompare(b));
}

/**
 * List supplies with search and filters (category, low, overstocked, archived), record using
 * one, add stock, reorder, and import or export the list as a spreadsheet.
 */
export default function SuppliesPage() {
  const { user, labSettings } = useAuth();
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [lowOnly, setLowOnly] = useState(false);
  const [overOnly, setOverOnly] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [form, setForm] = useState<{ supply?: Supply } | null>(null);
  const [importing, setImporting] = useState(false);
  const [searchParams] = useSearchParams();
  // The Dashboard links to a supply with ?supplyId=, which opens its details.
  const [detailId, setDetailId] = useState<string | null>(() => searchParams.get("supplyId"));
  const [stockAction, setStockAction] = useState<{ supply: Supply; action: StockAction; batch?: SupplyBatch } | null>(null);
  const [ordering, setOrdering] = useState<Supply | null>(null);
  const [receivingOrder, setReceivingOrder] = useState<ReagentOrder | null>(null);

  const canManage = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canChangeStock = canManage || user?.role === "tech";
  const approvalRequired = labSettings.order_approval_required !== false;

  const { data: supplies = [], isSuccess } = useQuery({
    queryKey: ["supplies", selectedLab, showArchived],
    queryFn: () => api.get<Supply[]>("/supplies/", { params: { include_inactive: showArchived } }).then((r) => r.data),
    enabled: !!selectedLab,
  });

  const categories = useMemo(() => distinctSorted(supplies.map((s) => s.category)), [supplies]);
  // Offered as suggestions in the form, so "Room 210, shelf B" isn't typed five different ways.
  const locations = useMemo(() => distinctSorted(supplies.map((s) => s.location)), [supplies]);

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase();
    return supplies.filter((s) => {
      if (showArchived ? s.is_active : !s.is_active) return false;
      if (category && s.category !== category) return false;
      if (lowOnly && !(s.is_low || s.on_hand === 0)) return false;
      if (overOnly && !s.is_over) return false;
      if (!q) return true;
      return [s.name, s.vendor, s.catalog_number, s.location, s.category, s.barcode]
        .some((f) => f?.toLowerCase().includes(q));
    });
  }, [supplies, search, category, lowOnly, overOnly, showArchived]);

  const lowCount = supplies.filter((s) => s.is_active && (s.is_low || s.on_hand === 0)).length;
  const overCount = supplies.filter((s) => s.is_active && s.is_over).length;
  const detail = detailId ? supplies.find((s) => s.id === detailId) ?? null : null;

  const takeOne = async (s: Supply) => {
    try {
      await api.post(`/supplies/${s.id}/use`, { quantity: 1 });
      addToast(`Used 1 ${s.unit_name} of ${s.name}`, "success");
      // Dropping below the reorder level may have flagged it for ordering.
      for (const key of ["supplies", "orders"]) queryClient.invalidateQueries({ queryKey: [key] });
    } catch (err) {
      addToast(errorDetail(err, "Could not record the use"), "danger");
    }
  };

  /** A delivery for an order on its way is received against that order, so the order closes
   *  and its packing slip stays with it; anything else goes straight into stock. */
  const receive = async (s: Supply) => {
    if (s.open_order && isReceivableStatus(s.open_order)) {
      try {
        const { data } = await api.get<ReagentOrder[]>("/orders/", { params: { supply_id: s.id, open_only: true } });
        const order = data.find(isReceivableOrder);
        if (order) {
          setReceivingOrder(order);
          return;
        }
      } catch {
        // Fall back to a plain receive; the stock still goes in.
      }
    }
    setStockAction({ supply: s, action: "receive" });
  };

  const printCountSheet = async () => {
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
      await downloadFile(`/supplies/count-sheet.pdf?tz=${encodeURIComponent(tz)}`, "SupplyCountSheet.pdf");
    } catch {
      addToast("Download failed", "danger");
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>Supplies</h1>
        <div className="filters">
          <button className="btn-chip btn-chip-secondary" onClick={printCountSheet} title="A sheet to count the shelves on paper">
            Print count sheet
          </button>
          {canChangeStock && (
            <button className="btn-chip btn-chip-secondary" onClick={() => navigate("/supplies/count")} title="Enter what you counted on the shelves">
              Enter counts
            </button>
          )}
          {canManage && (
            <button className="btn-chip btn-chip-secondary" onClick={() => setImporting(true)} title="Add or edit many supplies from a spreadsheet">
              Import from spreadsheet
            </button>
          )}
          {canManage && (
            <button className="btn-chip btn-chip-primary" onClick={() => setForm({})}>+ New Supply</button>
          )}
        </div>
      </div>
      <p className="page-desc">Gloves, tips, tubes, buffers and anything else the lab keeps on the shelf.</p>

      <div className="filters supply-filters">
        <input
          type="search"
          className="inventory-search"
          placeholder="Search supplies..."
          aria-label="Search supplies"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {categories.length > 0 && (
          <select value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
            <option value="">All categories</option>
            {categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        )}
        <button
          type="button"
          className={`btn-chip ${lowOnly ? "btn-chip-danger" : "btn-chip-secondary"}`}
          aria-pressed={lowOnly}
          onClick={() => setLowOnly(!lowOnly)}
        >
          Low or out{lowCount > 0 ? ` (${lowCount})` : ""}
        </button>
        {(overCount > 0 || overOnly) && (
          <button
            type="button"
            className={`btn-chip ${overOnly ? "btn-chip-primary" : "btn-chip-secondary"}`}
            aria-pressed={overOnly}
            onClick={() => setOverOnly(!overOnly)}
          >
            Overstocked ({overCount})
          </button>
        )}
        {canManage && (
          <button
            type="button"
            className={`btn-chip ${showArchived ? "btn-chip-primary" : "btn-chip-secondary"}`}
            aria-pressed={showArchived}
            onClick={() => setShowArchived(!showArchived)}
          >
            Archived
          </button>
        )}
      </div>

      {isSuccess && visible.length === 0 && (
        <EmptyState
          icon={Boxes}
          title={supplies.length === 0 ? "No supplies yet" : "Nothing matches"}
          description={
            supplies.length === 0
              ? canManage ? "Add the gloves, tips and buffers your lab keeps on hand with + New Supply." : "A supervisor can add the lab's supplies."
              : "Try a different search or filter."
          }
        />
      )}

      <div className="inventory-grid">
        {visible.map((s) => (
          <div
            key={s.id}
            className="inventory-card supply-card"
            data-testid="supply-card"
            role="button"
            tabIndex={0}
            onClick={() => setDetailId(s.id)}
            onKeyDown={(e) => { if (e.key === "Enter") setDetailId(s.id); }}
          >
            <div className="supply-card-title">{s.name}</div>
            <div className="supply-card-meta">
              {[s.category, s.vendor, s.catalog_number && `Cat # ${s.catalog_number}`].filter(Boolean).join(" · ") || " "}
            </div>
            {s.location && <div className="supply-card-meta">{s.location}</div>}
            <StockSummary count={s.on_hand} unit={s.unit_name} reorderAt={s.low_stock_threshold} maxAt={s.max_stock} />
            {s.open_order && (
              <span
                className={`badge ${ORDER_STATUS_BADGE[s.open_order]} supply-card-order`}
                title={orderStatusHint(s.open_order, approvalRequired)}
              >
                {orderStatusLabel(s.open_order, approvalRequired)}
              </span>
            )}
            {s.expired_quantity > 0 && (
              <div className="supply-card-warning">{s.expired_quantity} expired {pluralize(s.unit_name, s.expired_quantity)} to discard</div>
            )}
            {canChangeStock && s.is_active && (
              <div className="action-btns supply-card-actions" onClick={(e) => e.stopPropagation()}>
                <button type="button" className="btn-chip btn-chip-primary" disabled={s.on_hand === 0} onClick={() => takeOne(s)}>
                  Use 1
                </button>
                <button type="button" className="btn-chip btn-chip-secondary" onClick={() => void receive(s)}>
                  Receive
                </button>
                {(s.is_low || s.on_hand === 0) && !s.open_order && (
                  <button type="button" className="btn-chip btn-chip-secondary" onClick={() => setOrdering(s)}>
                    Order
                  </button>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {importing && <SupplyImportModal onClose={() => setImporting(false)} />}
      {form && <SupplyFormModal supply={form.supply} categories={categories} locations={locations} onClose={() => setForm(null)} />}
      {detail && !stockAction && !form && !ordering && !receivingOrder && (
        <SupplyDetailModal
          supply={detail}
          canChangeStock={canChangeStock}
          canManage={canManage}
          onAction={(action, batch) => (action === "receive" ? void receive(detail) : setStockAction({ supply: detail, action, batch }))}
          onOrder={() => setOrdering(detail)}
          onEdit={() => setForm({ supply: detail })}
          onClose={() => setDetailId(null)}
        />
      )}
      {stockAction && (
        <SupplyStockModal
          supply={stockAction.supply}
          action={stockAction.action}
          batch={stockAction.batch}
          onClose={() => setStockAction(null)}
        />
      )}
      {ordering && <OrderFormModal supply={ordering} onClose={() => setOrdering(null)} />}
      {receivingOrder && <ReceiveOrderModal order={receivingOrder} onClose={() => setReceivingOrder(null)} />}
    </div>
  );
}
