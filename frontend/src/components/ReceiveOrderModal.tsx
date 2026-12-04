// ── ReceiveOrderModal — receive an order's vials into inventory ──────────────
// One step from the order: the vials are added to the lot (created if new),
// placed in storage and counted toward the order. Used by the Orders page,
// the dashboard's incoming orders and Scan / Receive.

import { useMemo, useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Antibody, Lot, ReagentOrder } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import { Modal } from "./Modal";
import LotRegistrationForm, { EMPTY_LOT_FORM, type LotFormValues } from "./LotRegistrationForm";
import ReceiveSupplyOrderModal from "./ReceiveSupplyOrderModal";
import SearchableSelect from "./SearchableSelect";
import { ACCEPT, uploadOrderDocument } from "../utils/orderDocuments";
import { formatDay, orderItemLabel } from "../utils/orders";
import { antibodyLabel } from "../utils/format";

interface Props {
  order: ReagentOrder;
  /** Prefill from a scanned vial: its lot number and barcode. */
  initialLot?: Partial<LotFormValues>;
  onClose: () => void;
  onReceived?: (order: ReagentOrder) => void;
}

/** Receive an order: supplies go onto the shelf, reagents into a lot. */
export default function ReceiveOrderModal(props: Props) {
  return props.order.supply_id ? <ReceiveSupplyOrderModal {...props} /> : <ReceiveReagentModal {...props} />;
}

/**
 * Receive a reagent order. The user picks the reagent if the order didn't name one, enters or
 * picks the lot, chooses storage and can attach the packing slip. Quantity starts at what is
 * still owed on the order.
 */
function ReceiveReagentModal({ order, initialLot, onClose, onReceived }: Props) {
  const { labSettings } = useAuth();
  const { selectedLab, storageUnits } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const remaining = Math.max(1, order.quantity - order.quantity_received);
  const [antibodyId, setAntibodyId] = useState(order.antibody_id ?? "");
  const [form, setForm] = useState<LotFormValues>({ ...EMPTY_LOT_FORM, quantity: String(remaining), ...initialLot });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [packingSlip, setPackingSlip] = useState<File | null>(null);

  const { data: antibodies = [] } = useQuery({
    queryKey: ["antibodies", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: !order.antibody_id && !!selectedLab,
  });
  const { data: lots = [] } = useQuery({
    queryKey: ["lots", selectedLab],
    queryFn: () => api.get<Lot[]>("/lots/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: !!selectedLab,
  });
  // Lots this reagent already has, so a repeat delivery of the same lot is one tap.
  const knownLots = useMemo(
    () => lots
      .filter((l) => l.antibody_id === antibodyId && !l.is_archived)
      .sort((a, b) => b.created_at.localeCompare(a.created_at))
      .slice(0, 4),
    [lots, antibodyId],
  );
  const matchingLot = knownLots.find((l) => l.lot_number === form.lot_number.trim());

  const pickLot = (lot: Lot) =>
    setForm((f) => ({
      ...f,
      lot_number: lot.lot_number,
      expiration_date: lot.expiration_date ?? "",
      no_expiration_date: !lot.expiration_date,
    }));

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    const quantity = parseInt(form.quantity, 10);
    try {
      const res = await api.post<ReagentOrder>(`/orders/${order.id}/deliveries`, {
        quantity,
        lot_number: form.lot_number.trim(),
        vendor_barcode: form.vendor_barcode.trim() || null,
        expiration_date: form.expiration_date || null,
        no_expiration_date: form.no_expiration_date,
        antibody_id: order.antibody_id ? null : antibodyId || null,
        storage_unit_id: form.storage_unit_id || null,
      });
      addToast(
        res.data.status === "received"
          ? `${quantity} vial${quantity === 1 ? "" : "s"} added to inventory. Order complete.`
          : `${quantity} vial${quantity === 1 ? "" : "s"} added to inventory (${res.data.quantity_received} of ${res.data.quantity} received)`,
        "success",
      );
      if (packingSlip) {
        try {
          await uploadOrderDocument(order.id, packingSlip, "packing_slip");
        } catch {
          addToast("The vials were received, but the packing slip didn't upload. Add it from the order's Documents.", "danger");
        }
      }
      for (const key of ["orders", "lots", "antibodies", "temp-storage", "storage-units"]) {
        queryClient.invalidateQueries({ queryKey: [key] });
      }
      onReceived?.(res.data);
      onClose();
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Could not receive the vials");
    } finally {
      setSaving(false);
    }
  };

  const details = [
    `${order.quantity_received} of ${order.quantity} received`,
    order.vendor,
    order.po_number ? `PO ${order.po_number}` : null,
    order.expected_date ? `expected ${formatDay(order.expected_date)}` : null,
  ].filter(Boolean).join(" · ");

  return (
    <Modal onClose={onClose} ariaLabel="Receive order">
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>Receive {orderItemLabel(order)}</h2>
        <p className="page-desc">{details}</p>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {!order.antibody_id && (
            <div className="form-group">
              <label>Reagent</label>
              <SearchableSelect
                options={antibodies.map((ab) => ({ value: ab.id, label: antibodyLabel(ab) }))}
                value={antibodyId}
                onChange={setAntibodyId}
                placeholder="Search reagents..."
                ariaLabel="Reagent"
              />
            </div>
          )}
          {knownLots.length > 0 && (
            <div className="receive-known-lots">
              <span className="text-muted text-sm">Same lot as before?</span>
              {knownLots.map((l) => (
                <button
                  key={l.id}
                  type="button"
                  className={`btn-chip ${matchingLot?.id === l.id ? "btn-chip-primary" : "btn-chip-secondary"}`}
                  onClick={() => pickLot(l)}
                >
                  {l.lot_number}
                </button>
              ))}
            </div>
          )}
          <LotRegistrationForm
            values={form}
            onChange={setForm}
            storageUnits={storageUnits.filter((u) => !u.is_temporary)}
            storageEnabled={labSettings.storage_enabled !== false}
          />
          {matchingLot && (
            <p className="text-muted text-sm">These vials will be added to the existing lot {matchingLot.lot_number}.</p>
          )}
          <div className="form-group">
            <label htmlFor="receive-packing-slip">Packing slip (optional)</label>
            <input
              id="receive-packing-slip"
              type="file"
              accept={ACCEPT}
              onChange={(e) => setPackingSlip(e.target.files?.[0] ?? null)}
            />
            <span className="text-muted text-sm">A photo or scan is kept with the order. Add invoices and COAs from the order's Documents.</span>
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" disabled={saving || (!order.antibody_id && !antibodyId)}>
              {saving ? "Receiving..." : "Receive into inventory"}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
