// ── Supply modals ───────────────────────────────────────────────────────────
// Create/edit a supply, change its stock (receive, use, discard), and view its
// lots and history. All amounts are in the supply's unit (e.g. boxes); receiving
// can also be entered in its purchase pack (e.g. cases).

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Supply, SupplyBatch, SupplyMovement, SupplyMovementKind } from "../api/types";
import { useToast } from "../context/ToastContext";
import { Modal } from "./Modal";
import DatePicker from "./DatePicker";
import SearchableSelect from "./SearchableSelect";
import StockSummary from "./StockSummary";
import { formatDate, formatDateTime, formatDateTimeShort } from "../utils/format";
import { batchLabel, errorDetail } from "../utils/supplies";
import { inPackages, pluralize } from "../utils/stock";

/** Read a number field, treating a blank field as "not set" rather than zero. */
const intOrNull = (v: string) => (v.trim() ? parseInt(v, 10) : null);
/** Read a text field, treating a blank field as "not set" so the server clears it. */
const textOrNull = (v: string) => v.trim() || null;

// ── Create / edit ───────────────────────────────────────────────────────────

/**
 * Add or edit a supply: name, category, vendor, location, units and pack size, reorder level
 * and maximum, and whether it tracks lots and expiry.
 */
export function SupplyFormModal({ supply, categories, locations, onClose }: {
  supply?: Supply;
  /** Existing categories (suggested as the user types) and the lab's saved locations. */
  categories: string[];
  locations: string[];
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [v, setV] = useState({
    name: supply?.name ?? "",
    category: supply?.category ?? "",
    vendor: supply?.vendor ?? "",
    catalog_number: supply?.catalog_number ?? "",
    barcode: supply?.barcode ?? "",
    location: supply?.location ?? "",
    unit_name: supply?.unit_name ?? "box",
    package_name: supply?.package_name ?? "",
    units_per_package: String(supply?.units_per_package ?? 1),
    low_stock_threshold: supply?.low_stock_threshold != null ? String(supply.low_stock_threshold) : "",
    reorder_quantity: supply?.reorder_quantity != null ? String(supply.reorder_quantity) : "",
    max_stock: supply?.max_stock != null ? String(supply.max_stock) : "",
    tracks_expiry: supply?.tracks_expiry ?? false,
    notes: supply?.notes ?? "",
  });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const set = (k: keyof typeof v, value: string | boolean) => setV((prev) => ({ ...prev, [k]: value }));
  const unit = v.unit_name.trim() || "unit";
  const hasPackage = !!v.package_name.trim();

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    const body = {
      name: v.name.trim(),
      category: textOrNull(v.category),
      vendor: textOrNull(v.vendor),
      catalog_number: textOrNull(v.catalog_number),
      barcode: textOrNull(v.barcode),
      location: textOrNull(v.location),
      unit_name: unit,
      package_name: textOrNull(v.package_name),
      units_per_package: hasPackage ? Math.max(1, intOrNull(v.units_per_package) ?? 1) : 1,
      low_stock_threshold: intOrNull(v.low_stock_threshold),
      reorder_quantity: intOrNull(v.reorder_quantity),
      max_stock: intOrNull(v.max_stock),
      tracks_expiry: v.tracks_expiry,
      notes: textOrNull(v.notes),
    };
    try {
      if (supply) await api.patch(`/supplies/${supply.id}`, body);
      else await api.post("/supplies/", body);
      addToast(supply ? "Supply updated" : "Supply added", "success");
      queryClient.invalidateQueries({ queryKey: ["supplies"] });
      onClose();
    } catch (err) {
      setError(errorDetail(err, "Could not save the supply"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel={supply ? "Edit supply" : "New supply"}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>{supply ? "Edit Supply" : "New Supply"}</h2>
        <form onSubmit={handleSubmit} className="supply-form">
          <div className="form-group">
            <label htmlFor="supply-name">Name</label>
            <input id="supply-name" value={v.name} onChange={(e) => set("name", e.target.value)} placeholder="e.g. Nitrile gloves, size M" required />
          </div>
          <div className="form-row">
            <div className="form-group">
              <label htmlFor="supply-category">Category</label>
              <input id="supply-category" list="supply-categories" value={v.category} onChange={(e) => set("category", e.target.value)} placeholder="e.g. Gloves, Tips, Buffers" />
              <datalist id="supply-categories">
                {categories.map((c) => <option key={c} value={c} />)}
              </datalist>
            </div>
            <div className="form-group">
              <label htmlFor="supply-location">Location</label>
              <SearchableSelect
                id="supply-location"
                ariaLabel="Location"
                allowCreate
                value={v.location}
                onChange={(value) => set("location", value)}
                options={[{ value: "", label: "No location" }, ...locations.map((l) => ({ value: l, label: l }))]}
                placeholder="Pick or add a location"
              />
            </div>
          </div>
          <div className="form-row">
            <div className="form-group">
              <label htmlFor="supply-vendor">Vendor</label>
              <input id="supply-vendor" value={v.vendor} onChange={(e) => set("vendor", e.target.value)} />
            </div>
            <div className="form-group">
              <label htmlFor="supply-catalog">Catalog #</label>
              <input id="supply-catalog" value={v.catalog_number} onChange={(e) => set("catalog_number", e.target.value)} />
            </div>
          </div>

          <fieldset className="supply-form-section">
            <legend>How it's counted and bought</legend>
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="supply-unit">Counted by the</label>
                <input id="supply-unit" value={v.unit_name} onChange={(e) => set("unit_name", e.target.value)} placeholder="box" required />
              </div>
              <div className="form-group">
                <label htmlFor="supply-package">Ordered by the (optional)</label>
                <input id="supply-package" value={v.package_name} onChange={(e) => set("package_name", e.target.value)} placeholder="case" />
              </div>
              {hasPackage && (
                <div className="form-group">
                  <label htmlFor="supply-per-package">{pluralize(unit, 2)} per {v.package_name.trim()}</label>
                  <input id="supply-per-package" type="number" min={1} value={v.units_per_package} onChange={(e) => set("units_per_package", e.target.value)} required />
                </div>
              )}
            </div>
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="supply-reorder-at">Reorder at ({pluralize(unit, 2)})</label>
                <input id="supply-reorder-at" type="number" min={1} value={v.low_stock_threshold} onChange={(e) => set("low_stock_threshold", e.target.value)} placeholder="Optional" />
              </div>
              <div className="form-group">
                <label htmlFor="supply-order-qty">Order quantity ({pluralize(hasPackage ? v.package_name.trim() : unit, 2)})</label>
                <input id="supply-order-qty" type="number" min={1} value={v.reorder_quantity} onChange={(e) => set("reorder_quantity", e.target.value)} placeholder="Optional" />
              </div>
              <div className="form-group">
                <label htmlFor="supply-max">Max stock ({pluralize(unit, 2)})</label>
                <input id="supply-max" type="number" min={1} value={v.max_stock} onChange={(e) => set("max_stock", e.target.value)} placeholder="Optional" />
              </div>
            </div>
            <p className="field-hint">
              Below the reorder level the item shows as Low and is flagged for ordering. Above the max it shows as
              Overstocked and is listed in the daily alert email. With no order quantity, LabAid orders enough to fill back up to the max.
            </p>
          </fieldset>

          <label className="supply-form-check">
            <input type="checkbox" checked={v.tracks_expiry} onChange={(e) => set("tracks_expiry", e.target.checked)} />
            <span>
              Track lot and expiry
              <small>For buffers and solutions. Each delivery keeps its own lot and expiry, the oldest is used first, and expired stock stops counting.</small>
            </span>
          </label>

          <div className="form-row">
            <div className="form-group">
              <label htmlFor="supply-barcode">Barcode (optional)</label>
              <input id="supply-barcode" value={v.barcode} onChange={(e) => set("barcode", e.target.value)} />
            </div>
          </div>
          <div className="form-group">
            <label htmlFor="supply-notes">Notes</label>
            <textarea id="supply-notes" rows={2} value={v.notes} onChange={(e) => set("notes", e.target.value)} />
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" disabled={saving}>{saving ? "Saving..." : supply ? "Save" : "Add supply"}</button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}

// ── Receive / use / discard ─────────────────────────────────────────────────

export type StockAction = "receive" | "use" | "discard";

const ACTION_TITLE: Record<StockAction, string> = { receive: "Receive", use: "Use", discard: "Discard" };

/**
 * Receive, use or discard stock of a supply. Receiving can be entered in packs (cases) and is
 * converted to units; discarding takes from the chosen lot.
 */
export function SupplyStockModal({ supply, action, batch, onClose }: {
  supply: Supply;
  action: StockAction;
  /** For discard: the lot to discard from. */
  batch?: SupplyBatch;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [quantity, setQuantity] = useState(action === "discard" && batch ? String(batch.quantity) : "1");
  const [inPackagesMode, setInPackagesMode] = useState(action === "receive" && !!supply.package_name && supply.units_per_package > 1);
  const [lotNumber, setLotNumber] = useState("");
  const [expirationDate, setExpirationDate] = useState("");
  const [noExpiry, setNoExpiry] = useState(false);
  const [batchId, setBatchId] = useState("");
  // An expired lot is almost always discarded because it expired, so start
  // the required reason there and let the tech change it.
  const [note, setNote] = useState(action === "discard" && batch?.is_expired ? "Expired" : "");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const usable = supply.batches.filter((b) => !b.is_expired);
  const qty = parseInt(quantity, 10) || 0;
  const units = inPackagesMode ? qty * supply.units_per_package : qty;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      if (action === "receive") {
        await api.post(`/supplies/${supply.id}/receive`, {
          quantity: qty,
          in_packages: inPackagesMode,
          lot_number: supply.tracks_expiry ? lotNumber.trim() : null,
          expiration_date: supply.tracks_expiry && !noExpiry ? expirationDate || null : null,
          no_expiration_date: supply.tracks_expiry && noExpiry,
          note: textOrNull(note),
        });
        addToast(`Received ${units} ${pluralize(supply.unit_name, units)}`, "success");
      } else if (action === "use") {
        await api.post(`/supplies/${supply.id}/use`, { quantity: qty, batch_id: batchId || null, note: textOrNull(note) });
        addToast(`Used ${qty} ${pluralize(supply.unit_name, qty)}`, "success");
      } else {
        await api.post(`/supplies/${supply.id}/discard`, { batch_id: batch?.id, quantity: qty, reason: note.trim() });
        addToast(`Discarded ${qty} ${pluralize(supply.unit_name, qty)}`, "success");
      }
      // Use or discard may have flagged the supply for ordering.
      for (const key of ["supplies", "orders"]) queryClient.invalidateQueries({ queryKey: [key] });
      onClose();
    } catch (err) {
      setError(errorDetail(err, "Something went wrong"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel={`${ACTION_TITLE[action]} ${supply.name}`}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>{ACTION_TITLE[action]}: {supply.name}</h2>
        {action === "discard" && batch && <p className="page-desc">{batchLabel(batch)} · {batch.quantity} on hand</p>}
        <form onSubmit={handleSubmit} className="supply-form">
          <div className="form-row">
            <div className="form-group">
              <label htmlFor="supply-qty">Quantity</label>
              <input id="supply-qty" type="number" min={1} max={action === "discard" ? batch?.quantity : undefined} value={quantity} onChange={(e) => setQuantity(e.target.value)} required autoFocus />
            </div>
            {action === "receive" && supply.package_name && supply.units_per_package > 1 ? (
              <div className="form-group">
                <label htmlFor="supply-qty-unit">Unit</label>
                <select id="supply-qty-unit" value={inPackagesMode ? "package" : "unit"} onChange={(e) => setInPackagesMode(e.target.value === "package")}>
                  <option value="package">{pluralize(supply.package_name, 2)} ({supply.units_per_package} {pluralize(supply.unit_name, supply.units_per_package)} each)</option>
                  <option value="unit">{pluralize(supply.unit_name, 2)}</option>
                </select>
              </div>
            ) : (
              <div className="form-group supply-form-unit">
                <span>{pluralize(supply.unit_name, qty)}</span>
              </div>
            )}
          </div>
          {action === "receive" && inPackagesMode && qty > 0 && (
            <p className="field-hint">Adds {units} {pluralize(supply.unit_name, units)} to stock.</p>
          )}
          {action === "receive" && supply.tracks_expiry && (
            <div className="form-row">
              <div className="form-group">
                <label htmlFor="supply-lot">Lot number</label>
                <input id="supply-lot" value={lotNumber} onChange={(e) => setLotNumber(e.target.value)} required />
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
          {action === "use" && supply.tracks_expiry && usable.length > 1 && (
            <div className="form-group">
              <label htmlFor="supply-use-lot">From lot</label>
              <select id="supply-use-lot" value={batchId} onChange={(e) => setBatchId(e.target.value)}>
                <option value="">Soonest to expire first</option>
                {usable.map((b) => <option key={b.id} value={b.id}>{batchLabel(b)} ({b.quantity})</option>)}
              </select>
            </div>
          )}
          <div className="form-group">
            <label htmlFor="supply-note">{action === "discard" ? "Reason" : "Note (optional)"}</label>
            <input id="supply-note" value={note} onChange={(e) => setNote(e.target.value)} required={action === "discard"} placeholder={action === "discard" ? "e.g. Expired, damaged" : undefined} />
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="submit" className={action === "discard" ? "btn-danger" : undefined} disabled={saving}>
              {saving ? "Saving..." : ACTION_TITLE[action]}
            </button>
            <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
          </div>
        </form>
      </div>
    </Modal>
  );
}

// ── Details: lots and history ───────────────────────────────────────────────

const MOVEMENT_LABEL: Record<SupplyMovementKind, string> = {
  received: "Received",
  used: "Used",
  counted: "Counted",
  discarded: "Discarded",
};

/** How a history row shows its change: "+5", "-2", or "no change" for a count that matched the shelf. */
function movementAmount(m: SupplyMovement): string {
  if (m.kind === "counted" && m.quantity === 0) return "no change";
  return m.quantity > 0 ? `+${m.quantity}` : String(m.quantity);
}

/**
 * A supply's lots on the shelf and its stock history, with buttons for the stock actions and
 * editing the user's role allows.
 */
export function SupplyDetailModal({ supply, canChangeStock, canManage, onAction, onOrder, onEdit, onClose }: {
  supply: Supply;
  canChangeStock: boolean;
  canManage: boolean;
  onAction: (action: StockAction, batch?: SupplyBatch) => void;
  /** Start an order for this supply; hidden while one is already open. */
  onOrder: () => void;
  onEdit: () => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const { data: movements = [], isSuccess: historyLoaded } = useQuery({
    queryKey: ["supplies", "movements", supply.id],
    queryFn: () => api.get<SupplyMovement[]>(`/supplies/${supply.id}/movements`).then((r) => r.data),
  });
  const packs = inPackages(supply.on_hand, supply.unit_name, supply.package_name, supply.units_per_package);

  const setArchived = async (archive: boolean) => {
    try {
      await api.post(`/supplies/${supply.id}/${archive ? "archive" : "restore"}`);
      addToast(archive ? "Supply archived" : "Supply restored", "success");
      queryClient.invalidateQueries({ queryKey: ["supplies"] });
      onClose();
    } catch (err) {
      addToast(errorDetail(err, "Could not update the supply"), "danger");
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel={supply.name}>
      <div className="modal-content supply-detail" onClick={(e) => e.stopPropagation()}>
        <h2>{supply.name}</h2>
        <p className="page-desc">
          {[supply.category, supply.vendor, supply.catalog_number && `Cat # ${supply.catalog_number}`, supply.location].filter(Boolean).join(" · ") || "No details yet"}
        </p>
        <StockSummary count={supply.on_hand} unit={supply.unit_name} reorderAt={supply.low_stock_threshold} maxAt={supply.max_stock} detail={packs} />
        {supply.package_name && supply.units_per_package > 1 && (
          <p className="field-hint">Ordered by the {supply.package_name} ({supply.units_per_package} {pluralize(supply.unit_name, supply.units_per_package)} each){supply.reorder_quantity ? `, ${supply.reorder_quantity} at a time` : ""}.</p>
        )}
        {supply.notes && <p className="order-card-note">{supply.notes}</p>}

        {supply.tracks_expiry && (
          <>
            <h3 className="supply-detail-heading">Lots on hand</h3>
            {supply.batches.length === 0 ? (
              <p className="field-hint">None. Receive a delivery to add a lot.</p>
            ) : (
              <table className="supply-table">
                <thead><tr><th>Lot</th><th>Expires</th><th>Qty</th>{canChangeStock && <th />}</tr></thead>
                <tbody>
                  {supply.batches.map((b) => (
                    <tr key={b.id} className={b.is_expired ? "supply-row-expired" : undefined}>
                      <td>{b.lot_number ?? "No lot"}</td>
                      <td>{b.expiration_date ? formatDate(b.expiration_date) : "None printed"}{b.is_expired && <span className="badge badge-red" style={{ marginLeft: 6 }}>Expired</span>}</td>
                      <td>{b.quantity}</td>
                      {canChangeStock && (
                        <td><button type="button" className={`btn-chip ${b.is_expired ? "btn-chip-danger" : "btn-chip-secondary"}`} onClick={() => onAction("discard", b)}>Discard</button></td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}

        <h3 className="supply-detail-heading">History</h3>
        {!historyLoaded ? (
          <p className="field-hint">Loading...</p>
        ) : movements.length === 0 ? (
          <p className="field-hint">Nothing yet.</p>
        ) : (
          <table className="supply-table">
            <thead><tr><th>When</th><th>What</th><th>Change</th><th>Who</th></tr></thead>
            <tbody>
              {movements.map((m) => (
                <tr key={m.id}>
                  <td className="supply-history-when" title={formatDateTime(m.created_at)}>{formatDateTimeShort(m.created_at)}</td>
                  <td>
                    {MOVEMENT_LABEL[m.kind]}
                    {m.lot_number ? ` · Lot ${m.lot_number}` : ""}
                    {m.note && <div className="supply-table-note">{m.note}</div>}
                  </td>
                  <td>{movementAmount(m)}</td>
                  <td>{m.user_name ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <div className="action-btns supply-detail-actions">
          {canChangeStock && supply.is_active && (
            <>
              <button type="button" onClick={() => onAction("use")}>Use</button>
              <button type="button" className="btn-secondary" onClick={() => onAction("receive")}>Receive</button>
              {!supply.open_order && <button type="button" className="btn-secondary" onClick={onOrder}>Order</button>}
            </>
          )}
          {canManage && <button type="button" className="btn-secondary" onClick={onEdit}>Edit</button>}
          {canManage && (
            <button type="button" className="btn-secondary" onClick={() => setArchived(supply.is_active)}>
              {supply.is_active ? "Archive" : "Restore"}
            </button>
          )}
          <button type="button" className="btn-secondary" onClick={onClose}>Close</button>
        </div>
      </div>
    </Modal>
  );
}
