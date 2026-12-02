// ── OrderFormModal — new order (or edit an open one) ─────────────────────────
// Pick a reagent, or add a new one to inventory right here. Whoever may place
// orders can record it as already placed (PO, expected date) in the same step,
// so there is no separate "Mark ordered" round trip.

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Antibody, ReagentOrder } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import AntibodyForm, { EMPTY_AB_FORM, NEW_FLUORO_VALUE, type AntibodyFormValues } from "./AntibodyForm";
import { kitMarkersPayload } from "../utils/kitMarkers";
import DatePicker from "./DatePicker";
import { Modal } from "./Modal";
import SearchableSelect from "./SearchableSelect";

interface Props {
  order?: ReagentOrder;
  antibody?: Antibody;
  suggestedQuantity?: number;
  onClose: () => void;
}

const abLabel = (ab: Antibody) =>
  ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "Unnamed";

const intOrNull = (value: string) => (value.trim() ? parseInt(value, 10) : null);

/** The reagent fields the server needs, or an error message when a required one is missing. */
function newReagentPayload(v: AntibodyFormValues): { payload?: Record<string, unknown>; error?: string } {
  if (!v.designation) return { error: "Choose the reagent's designation" };
  const isIVD = v.designation === "ivd";
  const fluorochrome = v.fluorochrome_choice === NEW_FLUORO_VALUE ? v.new_fluorochrome.trim() : v.fluorochrome_choice;
  if (isIVD && (!v.name.trim() || !v.short_code.trim())) return { error: "Enter the product name and short code" };
  if (!isIVD && (!v.target.trim() || !fluorochrome)) return { error: "Enter the target and fluorochrome" };
  return {
    payload: {
      designation: v.designation,
      target: isIVD ? null : v.target.trim(),
      fluorochrome: isIVD ? null : fluorochrome,
      clone: isIVD ? null : v.clone.trim() || null,
      vendor: v.vendor.trim() || null,
      catalog_number: v.catalog_number.trim() || null,
      name: v.name.trim() || null,
      short_code: isIVD ? v.short_code.trim() || null : null,
      components: kitMarkersPayload(v),
      color: v.color || null,
      stability_days: intOrNull(v.stability_days),
      low_stock_threshold: intOrNull(v.low_stock_threshold),
      approved_low_threshold: intOrNull(v.approved_low_threshold),
      reorder_quantity: intOrNull(v.reorder_quantity),
    },
  };
}

export default function OrderFormModal({ order, antibody, suggestedQuantity, onClose }: Props) {
  const { user, labSettings } = useAuth();
  const { selectedLab, fluorochromes } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();

  const { data: antibodies = [] } = useQuery({
    queryKey: ["antibodies", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: !!selectedLab,
  });

  const isApprover = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canPlace = isApprover || labSettings.order_approval_required === false;
  // Orders made before "+ New reagent" existed may name an item with no reagent; keep editing them as text.
  const isLegacyItem = !!order && !order.antibody_id;
  const [isNewReagent, setIsNewReagent] = useState(false);
  const [newReagent, setNewReagent] = useState<AntibodyFormValues>(EMPTY_AB_FORM);
  const [showReagentValidation, setShowReagentValidation] = useState(false);
  const [alreadyPlaced, setAlreadyPlaced] = useState(canPlace);
  const [form, setForm] = useState({
    antibody_id: order?.antibody_id ?? antibody?.id ?? "",
    item_name: order?.item_name ?? "",
    vendor: order?.vendor ?? antibody?.vendor ?? "",
    catalog_number: order?.catalog_number ?? antibody?.catalog_number ?? "",
    quantity: String(order?.quantity ?? suggestedQuantity ?? antibody?.reorder_quantity ?? 1),
    unit_price: order?.unit_price ?? "",
    cost_center: order?.cost_center ?? "",
    notes: order?.notes ?? "",
    po_number: "",
    vendor_order_number: "",
    expected_date: "",
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const set = (field: keyof typeof form) => (value: string) => setForm((f) => ({ ...f, [field]: value }));

  const handleAntibodyChange = (id: string) => {
    const ab = antibodies.find((a) => a.id === id);
    setForm((f) => ({
      ...f,
      antibody_id: id,
      vendor: ab?.vendor ?? f.vendor,
      catalog_number: ab?.catalog_number ?? f.catalog_number,
      quantity: !order && !suggestedQuantity && ab?.reorder_quantity ? String(ab.reorder_quantity) : f.quantity,
    }));
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    let reagent: Record<string, unknown> | undefined;
    if (isNewReagent) {
      const built = newReagentPayload({ ...newReagent, vendor: newReagent.vendor || form.vendor, catalog_number: newReagent.catalog_number || form.catalog_number });
      if (built.error) {
        setShowReagentValidation(true);
        setError(built.error);
        return;
      }
      reagent = built.payload;
    }
    setSaving(true);
    const antibodyId = isLegacyItem || isNewReagent ? null : form.antibody_id || null;
    const common = {
      vendor: form.vendor.trim() || null,
      catalog_number: form.catalog_number.trim() || null,
      quantity: parseInt(form.quantity, 10),
      unit_price: form.unit_price.trim() || null,
      cost_center: form.cost_center.trim() || null,
      notes: form.notes.trim() || null,
    };
    try {
      if (order) {
        // Only send the item fields that changed: a legacy order linked to a reagent on receipt
        // keeps its original name, and the reagent is locked once vials arrive.
        await api.patch(`/orders/${order.id}`, {
          ...(antibodyId !== order.antibody_id && !isLegacyItem ? { antibody_id: antibodyId } : {}),
          ...(isLegacyItem ? { item_name: form.item_name.trim() || null } : {}),
          ...common,
        });
        addToast("Order updated", "success");
      } else {
        const placed = canPlace && alreadyPlaced;
        const res = await api.post<ReagentOrder>("/orders/", {
          antibody_id: antibodyId,
          new_antibody: reagent ?? null,
          ...common,
          mark_ordered: placed,
          ...(placed
            ? {
                po_number: form.po_number.trim() || null,
                vendor_order_number: form.vendor_order_number.trim() || null,
                expected_date: form.expected_date || null,
              }
            : {}),
        });
        const status = res.data.status;
        addToast(
          status === "ordered"
            ? "Order saved. Everyone will see it as expected on the dashboard."
            : status === "requested"
              ? "Order requested, waiting for approval"
              : "Order approved, ready to be placed",
          "success",
        );
        if (reagent) queryClient.invalidateQueries({ queryKey: ["antibodies"] });
      }
      queryClient.invalidateQueries({ queryKey: ["orders"] });
      onClose();
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
      setError(typeof detail === "string" ? detail : "Could not save the order");
    } finally {
      setSaving(false);
    }
  };

  const activeAntibodies = antibodies.filter((ab) => ab.is_active || ab.id === form.antibody_id);
  const submitLabel = order ? "Save" : canPlace && alreadyPlaced ? "Save Order" : "Request Order";

  return (
    <Modal onClose={onClose} ariaLabel={order ? "Edit order" : "New order"}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>{order ? "Edit Order" : antibody ? `Reorder ${abLabel(antibody)}` : "New Order"}</h2>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          {isLegacyItem ? (
            <div className="form-group">
              <label htmlFor="order-item-name">Item</label>
              <input id="order-item-name" value={form.item_name} onChange={(e) => set("item_name")(e.target.value)} required />
            </div>
          ) : isNewReagent ? (
            <div className="order-new-reagent">
              <div className="order-new-reagent-header">
                <strong>New reagent</strong>
                <button type="button" className="btn-link" onClick={() => setIsNewReagent(false)}>
                  Choose an existing reagent instead
                </button>
              </div>
              <p className="text-muted text-sm">It's added to inventory now, so you can receive it when it arrives.</p>
              <AntibodyForm
                values={newReagent}
                onChange={(v) => {
                  setNewReagent(v);
                  setForm((f) => ({ ...f, vendor: v.vendor, catalog_number: v.catalog_number }));
                }}
                fluorochromes={fluorochromes}
                layout="stacked"
                showValidation={showReagentValidation}
              />
            </div>
          ) : (
            <div className="form-group">
              <label>Reagent</label>
              <SearchableSelect
                options={activeAntibodies.map((ab) => ({ value: ab.id, label: abLabel(ab) }))}
                value={form.antibody_id}
                onChange={handleAntibodyChange}
                placeholder="Search reagents..."
                ariaLabel="Reagent"
              />
              {!order && !antibody && (
                <button type="button" className="btn-link order-new-reagent-link" onClick={() => setIsNewReagent(true)}>
                  + New reagent (not in inventory yet)
                </button>
              )}
            </div>
          )}
          {!isNewReagent && (
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="order-vendor">Vendor</label>
                <input id="order-vendor" value={form.vendor} onChange={(e) => set("vendor")(e.target.value)} />
              </div>
              <div className="form-group">
                <label htmlFor="order-catalog">Catalog #</label>
                <input id="order-catalog" value={form.catalog_number} onChange={(e) => set("catalog_number")(e.target.value)} />
              </div>
            </div>
          )}
          <div className="form-row">
            <div className="form-group">
              <label htmlFor="order-qty">Quantity (vials)</label>
              <input id="order-qty" type="number" min={1} value={form.quantity} onChange={(e) => set("quantity")(e.target.value)} required />
            </div>
            <div className="form-group">
              <label htmlFor="order-price">Unit price</label>
              <input id="order-price" type="number" min={0} step="0.01" value={form.unit_price} onChange={(e) => set("unit_price")(e.target.value)} placeholder="Optional" />
            </div>
          </div>
          <div className="form-group">
            <label htmlFor="order-cost-center">Cost center or grant</label>
            <input id="order-cost-center" value={form.cost_center} onChange={(e) => set("cost_center")(e.target.value)} placeholder="Optional" />
          </div>

          {!order && canPlace && (
            <fieldset className="order-placed-choice">
              <legend>Has this been ordered from the vendor?</legend>
              <label>
                <input type="radio" name="order-placed" checked={alreadyPlaced} onChange={() => setAlreadyPlaced(true)} />
                Yes, I placed it
              </label>
              <label>
                <input type="radio" name="order-placed" checked={!alreadyPlaced} onChange={() => setAlreadyPlaced(false)} />
                Not yet, add it to the list to order
              </label>
            </fieldset>
          )}
          {!order && canPlace && alreadyPlaced && (
            <>
              <div className="form-row">
                <div className="form-group">
                  <label htmlFor="order-po">PO number</label>
                  <input id="order-po" value={form.po_number} onChange={(e) => set("po_number")(e.target.value)} placeholder="Optional" />
                </div>
                <div className="form-group">
                  <label htmlFor="order-vendor-no">Vendor order #</label>
                  <input id="order-vendor-no" value={form.vendor_order_number} onChange={(e) => set("vendor_order_number")(e.target.value)} placeholder="Optional" />
                </div>
              </div>
              <div className="form-group">
                <label>Expected delivery</label>
                <DatePicker value={form.expected_date} onChange={set("expected_date")} placeholderText="Expected date" />
              </div>
            </>
          )}
          {!order && !canPlace && (
            <p className="text-muted text-sm">A supervisor approves the request and places the order.</p>
          )}

          <div className="form-group">
            <label htmlFor="order-notes">Notes</label>
            <textarea id="order-notes" rows={2} value={form.notes} onChange={(e) => set("notes")(e.target.value)} />
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" disabled={saving || (!isLegacyItem && !isNewReagent && !form.antibody_id)}>
              {saving ? "Saving..." : submitLabel}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
