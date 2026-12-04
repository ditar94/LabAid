// ── ReceiveSupplyOrderModal — receive a supply order onto the shelf ──────────
// The order is counted in what the lab buys (cases); stock is counted in what
// techs use (boxes), so the form shows both. A lot and expiry are asked for
// only when the supply tracks them.

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { ReagentOrder, Supply } from "../api/types";
import { useToast } from "../context/ToastContext";
import DatePicker from "./DatePicker";
import { Modal } from "./Modal";
import { ACCEPT, uploadOrderDocument } from "../utils/orderDocuments";
import { formatDay, orderItemLabel, orderQuantityText } from "../utils/orders";
import { pluralize } from "../utils/stock";
import { errorDetail } from "../utils/supplies";

interface Props {
  order: ReagentOrder;
  onClose: () => void;
  onReceived?: (order: ReagentOrder) => void;
}

/**
 * Record a supply delivery against its order. Quantity starts at what is still owed, and a
 * packing slip can be attached.
 */
export default function ReceiveSupplyOrderModal({ order, onClose, onReceived }: Props) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const remaining = Math.max(1, order.quantity - order.quantity_received);
  const [quantity, setQuantity] = useState(String(remaining));
  const [lotNumber, setLotNumber] = useState("");
  const [expirationDate, setExpirationDate] = useState("");
  const [noExpiry, setNoExpiry] = useState(false);
  const [packingSlip, setPackingSlip] = useState<File | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const { data: supply } = useQuery({
    queryKey: ["supply", order.supply_id],
    queryFn: () => api.get<Supply>(`/supplies/${order.supply_id}`).then((r) => r.data),
  });
  const tracksExpiry = !!supply?.tracks_expiry;
  const qty = parseInt(quantity, 10) || 0;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const res = await api.post<ReagentOrder>(`/orders/${order.id}/deliveries`, {
        quantity: qty,
        lot_number: tracksExpiry ? lotNumber.trim() : null,
        expiration_date: tracksExpiry && !noExpiry ? expirationDate || null : null,
        no_expiration_date: tracksExpiry && noExpiry,
      });
      const received = orderQuantityText(order, qty);
      addToast(
        res.data.status === "received"
          ? `${received} added to stock. Order complete.`
          : `${received} added to stock (${res.data.quantity_received} of ${res.data.quantity} received)`,
        "success",
      );
      if (packingSlip) {
        try {
          await uploadOrderDocument(order.id, packingSlip, "packing_slip");
        } catch {
          addToast("The delivery was received, but the packing slip didn't upload. Add it from the order's Documents.", "danger");
        }
      }
      for (const key of ["orders", "supplies"]) queryClient.invalidateQueries({ queryKey: [key] });
      onReceived?.(res.data);
      onClose();
    } catch (err) {
      setError(errorDetail(err, "Could not receive the delivery"));
    } finally {
      setSaving(false);
    }
  };

  const details = [
    `${order.quantity_received} of ${orderQuantityText(order, order.quantity)} received`,
    order.vendor,
    order.po_number ? `PO ${order.po_number}` : null,
    order.expected_date ? `expected ${formatDay(order.expected_date)}` : null,
  ].filter(Boolean).join(" · ");
  const packName = order.units_per_package && order.supply_package_name;
  const unitName = order.supply_unit_name ?? "unit";
  const units = qty * (order.units_per_package ?? 1);

  return (
    <Modal onClose={onClose} ariaLabel="Receive order">
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>Receive {orderItemLabel(order)}</h2>
        <p className="page-desc">{details}</p>
        <form onSubmit={handleSubmit} className="supply-form">
          <div className="form-row">
            <div className="form-group">
              <label htmlFor="receive-supply-qty">Quantity arrived</label>
              <input id="receive-supply-qty" type="number" min={1} max={100} value={quantity} onChange={(e) => setQuantity(e.target.value)} required autoFocus />
            </div>
            <div className="form-group supply-form-unit">
              <span>{pluralize(packName || unitName, qty)}</span>
            </div>
          </div>
          {packName && qty > 0 && (
            <p className="field-hint">Adds {units} {pluralize(unitName, units)} to stock.</p>
          )}
          {tracksExpiry && (
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="receive-supply-lot">Lot number</label>
                <input id="receive-supply-lot" value={lotNumber} onChange={(e) => setLotNumber(e.target.value)} required />
              </div>
              <div className="form-group expiry-input">
                <label>Expiration date</label>
                <DatePicker value={expirationDate} onChange={setExpirationDate} placeholderText="Expiration date" required={!noExpiry} disabled={noExpiry} />
                <label className="expiry-input-toggle">
                  <input type="checkbox" checked={noExpiry} onChange={(e) => { setNoExpiry(e.target.checked); if (e.target.checked) setExpirationDate(""); }} />
                  No expiry printed
                </label>
              </div>
            </div>
          )}
          <div className="form-group">
            <label htmlFor="receive-supply-slip">Packing slip (optional)</label>
            <input id="receive-supply-slip" type="file" accept={ACCEPT} onChange={(e) => setPackingSlip(e.target.files?.[0] ?? null)} />
            <span className="text-muted text-sm">A photo or scan is kept with the order.</span>
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" disabled={saving || !supply}>
              {saving ? "Receiving..." : "Receive into stock"}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
