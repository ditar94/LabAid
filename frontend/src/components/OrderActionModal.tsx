// ── OrderActionModal — one status change on an order ─────────────────────────
// Reject, mark ordered (or back in stock), backorder, or cancel. Used by the
// Orders page and the dashboard's order badges.

import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { ReagentOrder } from "../api/types";
import { useToast } from "../context/ToastContext";
import DatePicker from "./DatePicker";
import { Modal } from "./Modal";
import { orderItemLabel, orderQuantityText } from "../utils/orders";

export type OrderActionKind = "reject" | "order" | "backorder" | "cancel";

const ACTION_TITLE: Record<OrderActionKind, string> = {
  reject: "Reject Request",
  order: "Mark as Ordered",
  backorder: "Mark as Backordered",
  cancel: "Cancel Order",
};

const ACTION_DONE: Record<OrderActionKind, string> = {
  reject: "Request rejected",
  order: "Marked as ordered",
  backorder: "Marked as backordered",
  cancel: "Order cancelled",
};

/** The server's explanation of why the change was refused, or the fallback when it sent none. */
const errorDetail = (err: unknown, fallback: string) => {
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
};

/**
 * Confirm one status change, with an optional note (a reason for a rejection, for example)
 * that is kept on the order's history.
 */
export default function OrderActionModal({ order, kind, onClose }: { order: ReagentOrder; kind: OrderActionKind; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [note, setNote] = useState("");
  const [poNumber, setPoNumber] = useState(order.po_number ?? "");
  const [vendorOrderNumber, setVendorOrderNumber] = useState(order.vendor_order_number ?? "");
  const [expectedDate, setExpectedDate] = useState(order.expected_date ?? "");
  const [unitPrice, setUnitPrice] = useState(order.unit_price ?? "");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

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
          unit_price: unitPrice.trim() || null,
        });
      } else if (kind === "backorder") {
        await api.post(`/orders/${order.id}/backorder`, { expected_date: expectedDate || null });
      } else {
        await api.post(`/orders/${order.id}/cancel`, { cancel_note: note.trim() || null });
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
        <p className="page-desc">{orderItemLabel(order)} &middot; {orderQuantityText(order, order.quantity)}</p>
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
          {kind === "order" && (
            <div className="form-group">
              <label htmlFor="order-unit-price">Unit price</label>
              <input id="order-unit-price" type="number" min={0} step="0.01" inputMode="decimal" value={unitPrice} onChange={(e) => setUnitPrice(e.target.value)} placeholder="From the quote or cart" />
            </div>
          )}
          {(kind === "order" || kind === "backorder") && (
            <div className="form-group">
              <label>Expected delivery</label>
              <DatePicker value={expectedDate} onChange={setExpectedDate} placeholderText="Expected date" />
            </div>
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

