import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Antibody, ReagentOrder } from "../api/types";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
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

export default function OrderFormModal({ order, antibody, suggestedQuantity, onClose }: Props) {
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();

  const { data: antibodies = [] } = useQuery({
    queryKey: ["antibodies", selectedLab],
    queryFn: () => api.get<Antibody[]>("/antibodies/", { params: { lab_id: selectedLab } }).then((r) => r.data),
    enabled: !!selectedLab,
  });

  const [isFreeText, setIsFreeText] = useState(!!order && !order.antibody_id);
  const [form, setForm] = useState({
    antibody_id: order?.antibody_id ?? antibody?.id ?? "",
    item_name: order?.item_name ?? "",
    vendor: order?.vendor ?? antibody?.vendor ?? "",
    catalog_number: order?.catalog_number ?? antibody?.catalog_number ?? "",
    quantity: String(order?.quantity ?? suggestedQuantity ?? 1),
    unit_price: order?.unit_price ?? "",
    cost_center: order?.cost_center ?? "",
    notes: order?.notes ?? "",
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
    }));
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    const antibodyId = isFreeText ? null : form.antibody_id || null;
    const itemName = isFreeText ? form.item_name.trim() || null : null;
    // When editing, only send the item fields that changed: a free-text order linked to an
    // antibody on receipt keeps its original name, and the antibody is locked once vials arrive.
    const body = {
      ...(!order || antibodyId !== order.antibody_id ? { antibody_id: antibodyId } : {}),
      ...(!order || isFreeText ? { item_name: itemName } : {}),
      vendor: form.vendor.trim() || null,
      catalog_number: form.catalog_number.trim() || null,
      quantity: parseInt(form.quantity, 10),
      unit_price: form.unit_price.trim() || null,
      cost_center: form.cost_center.trim() || null,
      notes: form.notes.trim() || null,
    };
    try {
      if (order) {
        await api.patch(`/orders/${order.id}`, body);
        addToast("Order updated", "success");
      } else {
        const res = await api.post<ReagentOrder>("/orders/", body);
        addToast(res.data.status === "requested" ? "Order requested, waiting for approval" : "Order approved", "success");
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

  return (
    <Modal onClose={onClose} ariaLabel={order ? "Edit order" : "New order"}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>{order ? "Edit Order" : "New Order"}</h2>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <label className="order-form-toggle">
            <input type="checkbox" checked={isFreeText} onChange={(e) => setIsFreeText(e.target.checked)} />
            Item is not in inventory yet
          </label>
          {isFreeText ? (
            <div className="form-group">
              <label htmlFor="order-item-name">Item</label>
              <input
                id="order-item-name"
                value={form.item_name}
                onChange={(e) => set("item_name")(e.target.value)}
                placeholder="e.g. CD19 BV421, clone HIB19"
                required
              />
            </div>
          ) : (
            <div className="form-group">
              <label>Antibody</label>
              <SearchableSelect
                options={activeAntibodies.map((ab) => ({ value: ab.id, label: abLabel(ab) }))}
                value={form.antibody_id}
                onChange={handleAntibodyChange}
                placeholder="Search antibodies..."
                ariaLabel="Antibody"
              />
            </div>
          )}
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
          <div className="form-group">
            <label htmlFor="order-notes">Notes</label>
            <textarea id="order-notes" rows={2} value={form.notes} onChange={(e) => set("notes")(e.target.value)} />
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" disabled={saving || (!isFreeText && !form.antibody_id)}>
              {saving ? "Saving..." : order ? "Save" : "Request Order"}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
