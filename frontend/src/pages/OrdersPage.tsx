/**
 * Orders page: open orders and history, with request, approve, place, receive and cancel
 * actions depending on the user's role.
 */

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ShoppingCart } from "lucide-react";
import api from "../api/client";
import type { ReagentOrder, ReagentOrderReceipt } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import EmptyState from "../components/EmptyState";
import OrderActionModal, { type OrderActionKind } from "../components/OrderActionModal";
import OrderDocumentsModal from "../components/OrderDocumentsModal";
import OrderFormModal from "../components/OrderFormModal";
import ReceiveOrderModal from "../components/ReceiveOrderModal";
import { downloadFile } from "../utils/download";
import { formatDate, formatMoney } from "../utils/format";
import {
  ORDER_STATUS_BADGE,
  formatDay,
  isOpenOrder,
  isReceivableOrder,
  orderItemLabel,
  orderQuantityText,
  orderStatusHint,
  orderStatusLabel,
} from "../utils/orders";

/** "Dana Admin, 12/1/2026", leaving out whichever part is missing. */
function whoAndWhen(name: string | null | undefined, date: string | null | undefined): string {
  return [name, date ? formatDate(date) : null].filter(Boolean).join(", ") || "\u2014";
}

/** "SX25-12456 (3), SX25-13001 (1)": amount per lot, adding up partial deliveries into the same lot.
 *  Supplies that don't track lots have none to list, so their receipts are skipped. */
function receiptsByLot(receipts: ReagentOrderReceipt[]): string {
  const totals = new Map<string, { label: string; quantity: number }>();
  for (const r of receipts) {
    const key = r.lot_id ?? r.lot_number;
    if (!key) continue;
    const entry = totals.get(key) ?? { label: r.lot_number ?? "?", quantity: 0 };
    entry.quantity += r.quantity;
    totals.set(key, entry);
  }
  return [...totals.values()].map((t) => `${t.label} (${t.quantity})`).join(", ");
}

/** The server's error message when it sent a readable one, otherwise the fallback. */
const errorDetail = (err: unknown, fallback: string) => {
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
};

/** The Orders page. */
export default function OrdersPage() {
  const { user, labSettings } = useAuth();
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [view, setView] = useState<"open" | "all">("open");
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<ReagentOrder | null>(null);
  const [action, setAction] = useState<{ order: ReagentOrder; kind: OrderActionKind } | null>(null);
  const [receiving, setReceiving] = useState<ReagentOrder | null>(null);
  const [documentsFor, setDocumentsFor] = useState<ReagentOrder | null>(null);

  const isApprover = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canWrite = isApprover || user?.role === "tech";
  const approvalRequired = labSettings.order_approval_required !== false;
  const canPlace = isApprover || (canWrite && !approvalRequired);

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
      await downloadFile(path, fallbackName);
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
              <span className={`badge ${ORDER_STATUS_BADGE[o.status]}`} title={orderStatusHint(o.status, approvalRequired)}>
                {orderStatusLabel(o.status, approvalRequired)}
              </span>
            </div>
            <div className="order-card-grid">
              <div className="dash-card-row"><span>Quantity</span><span>{o.quantity_received > 0 ? `${o.quantity_received} of ${orderQuantityText(o, o.quantity)} received` : orderQuantityText(o, o.quantity)}</span></div>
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
                <div className="dash-card-row"><span>Total</span><span>{formatMoney(parseFloat(o.unit_price) * o.quantity)}</span></div>
              )}
              {o.cost_center && <div className="dash-card-row"><span>Cost center</span><span>{o.cost_center}</span></div>}
              {o.receipts.some((r) => r.lot_number) && (
                <div className="dash-card-row"><span>Lots</span><span>{receiptsByLot(o.receipts)}</span></div>
              )}
            </div>
            {o.notes && <p className="order-card-note">{o.notes}</p>}
            {o.rejection_note && <p className="order-card-note">Rejected: {o.rejection_note}</p>}
            {o.cancel_note && <p className="order-card-note">Cancelled: {o.cancel_note}</p>}
            <div className="action-btns order-card-actions">
              {isOpenOrder(o) && canWrite && (
                <>
                  {isApprover && o.status === "requested" && (
                    <>
                      <button className="btn-chip btn-chip-success" onClick={() => approve(o)}>Approve</button>
                      <button className="btn-chip btn-chip-danger" onClick={() => setAction({ order: o, kind: "reject" })}>Reject</button>
                    </>
                  )}
                  {((isApprover && o.status === "requested") || (canPlace && (o.status === "approved" || o.status === "backordered"))) && (
                    <button className="btn-chip btn-chip-primary" onClick={() => setAction({ order: o, kind: "order" })}>
                      {o.status === "backordered" ? "Back in stock" : "Mark ordered"}
                    </button>
                  )}
                  {isApprover && o.status === "ordered" && (
                    <button className="btn-chip btn-chip-secondary" onClick={() => setAction({ order: o, kind: "backorder" })}>Backordered</button>
                  )}
                  {isReceivableOrder(o) && (
                    <button className="btn-chip btn-chip-primary" onClick={() => setReceiving(o)}>Receive</button>
                  )}
                  {canEditOrder(o) && (
                    <button className="btn-chip btn-chip-secondary" onClick={() => setEditing(o)}>Edit</button>
                  )}
                  {canEditOrder(o) && (
                    <button className="btn-chip btn-chip-secondary" onClick={() => setAction({ order: o, kind: "cancel" })}>Cancel order</button>
                  )}
                </>
              )}
              <button className="btn-chip btn-chip-secondary" onClick={() => setDocumentsFor(o)}>
                Documents{o.document_count > 0 ? ` (${o.document_count})` : ""}
              </button>
            </div>
          </div>
        ))}
      </div>

      {showForm && <OrderFormModal onClose={() => setShowForm(false)} />}
      {editing && <OrderFormModal order={editing} onClose={() => setEditing(null)} />}
      {documentsFor && <OrderDocumentsModal order={documentsFor} onClose={() => setDocumentsFor(null)} />}
      {receiving && <ReceiveOrderModal order={receiving} onClose={() => setReceiving(null)} />}
      {action && <OrderActionModal order={action.order} kind={action.kind} onClose={() => setAction(null)} />}
    </div>
  );
}
