import { useMemo, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ShoppingCart } from "lucide-react";
import api from "../api/client";
import type { Antibody, Lot, ReagentOrder, ReagentOrderReceipt } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import { Modal } from "../components/Modal";
import DatePicker from "../components/DatePicker";
import EmptyState from "../components/EmptyState";
import OrderFormModal from "../components/OrderFormModal";
import SearchableSelect from "../components/SearchableSelect";
import { formatDate } from "../utils/format";
import {
  ORDER_STATUS_BADGE,
  ORDER_STATUS_LABEL,
  formatDay,
  isOpenOrder,
  isReceivableOrder,
  orderItemLabel,
} from "../utils/orders";

/** "Dana Admin, 12/1/2026", leaving out whichever part is missing. */
function whoAndWhen(name: string | null | undefined, date: string | null | undefined): string {
  return [name, date ? formatDate(date) : null].filter(Boolean).join(", ") || "\u2014";
}

/** "SX25-12456 (3), SX25-13001 (1)": vials per lot, adding up partial deliveries into the same lot. */
function receiptsByLot(receipts: ReagentOrderReceipt[]): string {
  const totals = new Map<string, { label: string; quantity: number }>();
  for (const r of receipts) {
    const entry = totals.get(r.lot_id) ?? { label: r.lot_number ?? "?", quantity: 0 };
    entry.quantity += r.quantity;
    totals.set(r.lot_id, entry);
  }
  return [...totals.values()].map((t) => `${t.label} (${t.quantity})`).join(", ");
}

type ActionKind = "reject" | "order" | "backorder" | "cancel" | "receive";

const ACTION_TITLE: Record<ActionKind, string> = {
  reject: "Reject Request",
  order: "Mark as Ordered",
  backorder: "Mark as Backordered",
  cancel: "Cancel Order",
  receive: "Receive Against Order",
};

const ACTION_DONE: Record<ActionKind, string> = {
  reject: "Request rejected",
  order: "Marked as ordered",
  backorder: "Marked as backordered",
  cancel: "Order cancelled",
  receive: "Vials counted toward the order",
};

const errorDetail = (err: unknown, fallback: string) => {
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
};

function OrderActionModal({ order, kind, onClose }: { order: ReagentOrder; kind: ActionKind; onClose: () => void }) {
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [note, setNote] = useState("");
  const [poNumber, setPoNumber] = useState(order.po_number ?? "");
  const [vendorOrderNumber, setVendorOrderNumber] = useState(order.vendor_order_number ?? "");
  const [expectedDate, setExpectedDate] = useState(order.expected_date ?? "");
  const [antibodyId, setAntibodyId] = useState(order.antibody_id ?? "");
  const [lotId, setLotId] = useState("");
  const [quantity, setQuantity] = useState(String(Math.max(1, order.quantity - order.quantity_received)));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const { data: antibodies = [] } = useQuery({
    queryKey: ["antibodies", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: kind === "receive" && !order.antibody_id && !!selectedLab,
  });
  const { data: lots = [] } = useQuery({
    queryKey: ["lots", selectedLab],
    queryFn: () => api.get<Lot[]>("/lots/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: kind === "receive" && !!selectedLab,
  });
  const antibodyLots = useMemo(
    () => lots
      .filter((l) => l.antibody_id === antibodyId && !l.is_archived)
      .sort((a, b) => b.created_at.localeCompare(a.created_at)),
    [lots, antibodyId],
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      if (kind === "reject") {
        await api.post(`/orders/${order.id}/reject`, { rejection_note: note });
      } else if (kind === "order") {
        await api.post(`/orders/${order.id}/order`, {
          po_number: poNumber.trim() || null,
          vendor_order_number: vendorOrderNumber.trim() || null,
          expected_date: expectedDate || null,
        });
      } else if (kind === "backorder") {
        await api.post(`/orders/${order.id}/backorder`, { expected_date: expectedDate || null });
      } else if (kind === "cancel") {
        await api.post(`/orders/${order.id}/cancel`, { cancel_note: note.trim() || null });
      } else {
        await api.post(`/orders/${order.id}/receive`, { lot_id: lotId, quantity: parseInt(quantity, 10) });
      }
      addToast(ACTION_DONE[kind], "success");
      queryClient.invalidateQueries({ queryKey: ["orders"] });
      onClose();
    } catch (err) {
      setError(errorDetail(err, "Something went wrong"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel={ACTION_TITLE[kind]}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>{ACTION_TITLE[kind]}</h2>
        <p className="page-desc">{orderItemLabel(order)} &middot; {order.quantity} vial{order.quantity === 1 ? "" : "s"}</p>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {(kind === "reject" || kind === "cancel") && (
            <div className="form-group">
              <label htmlFor="order-action-note">{kind === "reject" ? "Reason" : "Reason (optional)"}</label>
              <textarea id="order-action-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} required={kind === "reject"} />
            </div>
          )}
          {kind === "order" && (
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="order-po">PO number</label>
                <input id="order-po" value={poNumber} onChange={(e) => setPoNumber(e.target.value)} />
              </div>
              <div className="form-group">
                <label htmlFor="order-vendor-no">Vendor order #</label>
                <input id="order-vendor-no" value={vendorOrderNumber} onChange={(e) => setVendorOrderNumber(e.target.value)} />
              </div>
            </div>
          )}
          {(kind === "order" || kind === "backorder") && (
            <div className="form-group">
              <label>Expected delivery</label>
              <DatePicker value={expectedDate} onChange={setExpectedDate} placeholderText="Expected date" />
            </div>
          )}
          {kind === "receive" && (
            <>
              <p className="text-muted text-sm">
                Receive the vials on Scan / Search first, then pick the lot here to count them toward this order.
              </p>
              {!order.antibody_id && (
                <div className="form-group">
                  <label>Antibody</label>
                  <SearchableSelect
                    options={antibodies.map((ab) => ({
                      value: ab.id,
                      label: ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "Unnamed",
                    }))}
                    value={antibodyId}
                    onChange={(id) => { setAntibodyId(id); setLotId(""); }}
                    placeholder="Search antibodies..."
                    ariaLabel="Antibody"
                  />
                </div>
              )}
              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="order-lot">Lot</label>
                  <select id="order-lot" value={lotId} onChange={(e) => setLotId(e.target.value)} required>
                    <option value="">{antibodyLots.length ? "Choose a lot" : "No lots yet"}</option>
                    {antibodyLots.map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.lot_number} (received {formatDate(l.created_at)})
                      </option>
                    ))}
                  </select>
                </div>
                <div className="form-group">
                  <label htmlFor="order-receive-qty">Vials</label>
                  <input id="order-receive-qty" type="number" min={1} value={quantity} onChange={(e) => setQuantity(e.target.value)} required />
                </div>
              </div>
            </>
          )}
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" className={kind === "reject" || kind === "cancel" ? "btn-danger" : undefined} disabled={saving}>
              {saving ? "Saving..." : ACTION_TITLE[kind]}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Close</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}

export default function OrdersPage() {
  const { user } = useAuth();
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [view, setView] = useState<"open" | "all">("open");
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<ReagentOrder | null>(null);
  const [action, setAction] = useState<{ order: ReagentOrder; kind: ActionKind } | null>(null);

  const isApprover = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canWrite = isApprover || user?.role === "tech";

  const { data: orders = [], isSuccess } = useQuery({
    queryKey: ["orders", selectedLab],
    queryFn: () => api.get<ReagentOrder[]>("/orders/").then((r) => r.data),
    enabled: !!selectedLab,
  });

  const visible = view === "open" ? orders.filter(isOpenOrder) : orders;
  const openCount = orders.filter(isOpenOrder).length;

  const approve = async (order: ReagentOrder) => {
    try {
      await api.post(`/orders/${order.id}/approve`);
      addToast("Order approved", "success");
      queryClient.invalidateQueries({ queryKey: ["orders"] });
    } catch (err) {
      addToast(errorDetail(err, "Could not approve the order"), "danger");
    }
  };

  const downloadCsv = async (path: string, fallbackName: string) => {
    try {
      const res = await api.get(path, { responseType: "blob" });
      const match = (res.headers["content-disposition"] || "").match(/filename="?([^"]+)"?/);
      const filename = match ? match[1] : fallbackName;
      const url = URL.createObjectURL(res.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch {
      addToast("Download failed", "danger");
    }
  };

  const canEditOrder = (o: ReagentOrder) =>
    (o.requested_by === user?.id && o.status === "requested") || (isApprover && isOpenOrder(o));

  return (
    <div>
      <div className="page-header">
        <h1>Orders</h1>
        <div className="filters">
          {isApprover && (
            <>
              <button
                className="btn-chip btn-chip-secondary"
                title="Approved orders not yet placed, grouped by vendor"
                onClick={() => downloadCsv("/orders/purchasing-list.csv", "PurchasingList.csv")}
              >
                Purchasing list
              </button>
              <button
                className="btn-chip btn-chip-secondary"
                title="All orders with prices, cost centers and delivery times"
                onClick={() => downloadCsv("/orders/history.csv", "OrderHistory.csv")}
              >
                Order history
              </button>
            </>
          )}
          {canWrite && (
            <button className="btn-chip btn-chip-primary" onClick={() => setShowForm(true)}>
              + New Order
            </button>
          )}
        </div>
      </div>

      <div className="guide-tabs" role="tablist">
        <button
          className={`guide-tab-btn${view === "open" ? " active" : ""}`}
          role="tab"
          aria-selected={view === "open"}
          onClick={() => setView("open")}
        >
          Open ({openCount})
        </button>
        <button
          className={`guide-tab-btn${view === "all" ? " active" : ""}`}
          role="tab"
          aria-selected={view === "all"}
          onClick={() => setView("all")}
        >
          All
        </button>
      </div>

      {isSuccess && visible.length === 0 && (
        <EmptyState
          icon={ShoppingCart}
          title={view === "open" ? "No open orders" : "No orders yet"}
          description="Use Reorder on a low-stock antibody, or + New Order, to request reagents."
        />
      )}

      <div className="dash-card-list">
        {visible.map((o) => (
          <div key={o.id} className="dash-card order-card" data-testid="order-card">
            <div className="dash-card-title">
              {orderItemLabel(o)}
              <span className={`badge ${ORDER_STATUS_BADGE[o.status]}`}>{ORDER_STATUS_LABEL[o.status]}</span>
            </div>
            <div className="order-card-grid">
              <div className="dash-card-row"><span>Quantity</span><span>{o.quantity_received > 0 ? `${o.quantity_received} of ${o.quantity} received` : o.antibody_id ? `${o.quantity} vial${o.quantity === 1 ? "" : "s"}` : o.quantity}</span></div>
              <div className="dash-card-row"><span>Vendor</span><span>{[o.vendor, o.catalog_number].filter(Boolean).join(" · ") || "—"}</span></div>
              <div className="dash-card-row"><span>Requested</span><span>{whoAndWhen(o.requested_by_name, o.created_at)}</span></div>
              {o.approved_by_name && o.status !== "rejected" && (
                <div className="dash-card-row"><span>Approved</span><span>{whoAndWhen(o.approved_by_name, o.approved_at)}</span></div>
              )}
              {o.ordered_at && (
                <div className="dash-card-row"><span>Ordered</span><span>{whoAndWhen(o.ordered_by_name, o.ordered_at)}</span></div>
              )}
              {o.po_number && <div className="dash-card-row"><span>PO #</span><span>{o.po_number}</span></div>}
              {o.vendor_order_number && <div className="dash-card-row"><span>Vendor order #</span><span>{o.vendor_order_number}</span></div>}
              {o.expected_date && isOpenOrder(o) && (
                <div className="dash-card-row"><span>Expected</span><span>{formatDay(o.expected_date)}</span></div>
              )}
              {o.unit_price && (
                <div className="dash-card-row"><span>Total</span><span>${(parseFloat(o.unit_price) * o.quantity).toFixed(2)}</span></div>
              )}
              {o.cost_center && <div className="dash-card-row"><span>Cost center</span><span>{o.cost_center}</span></div>}
              {o.receipts.length > 0 && (
                <div className="dash-card-row"><span>Lots</span><span>{receiptsByLot(o.receipts)}</span></div>
              )}
            </div>
            {o.notes && <p className="order-card-note">{o.notes}</p>}
            {o.rejection_note && <p className="order-card-note">Rejected: {o.rejection_note}</p>}
            {o.cancel_note && <p className="order-card-note">Cancelled: {o.cancel_note}</p>}
            {isOpenOrder(o) && canWrite && (
              <div className="action-btns order-card-actions">
                {isApprover && o.status === "requested" && (
                  <>
                    <button className="btn-chip btn-chip-success" onClick={() => approve(o)}>Approve</button>
                    <button className="btn-chip btn-chip-danger" onClick={() => setAction({ order: o, kind: "reject" })}>Reject</button>
                  </>
                )}
                {isApprover && (o.status === "approved" || o.status === "backordered") && (
                  <button className="btn-chip btn-chip-primary" onClick={() => setAction({ order: o, kind: "order" })}>
                    {o.status === "backordered" ? "Back in stock" : "Mark ordered"}
                  </button>
                )}
                {isApprover && o.status === "ordered" && (
                  <button className="btn-chip btn-chip-secondary" onClick={() => setAction({ order: o, kind: "backorder" })}>Backordered</button>
                )}
                {isReceivableOrder(o) && (
                  <button className="btn-chip btn-chip-primary" onClick={() => setAction({ order: o, kind: "receive" })}>Receive</button>
                )}
                {canEditOrder(o) && (
                  <button className="btn-chip btn-chip-secondary" onClick={() => setEditing(o)}>Edit</button>
                )}
                {canEditOrder(o) && (
                  <button className="btn-chip btn-chip-secondary" onClick={() => setAction({ order: o, kind: "cancel" })}>Cancel order</button>
                )}
              </div>
            )}
          </div>
        ))}
      </div>

      {showForm && <OrderFormModal onClose={() => setShowForm(false)} />}
      {editing && <OrderFormModal order={editing} onClose={() => setEditing(null)} />}
      {action && <OrderActionModal order={action.order} kind={action.kind} onClose={() => setAction(null)} />}
    </div>
  );
}
