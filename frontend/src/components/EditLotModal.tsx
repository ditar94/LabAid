/**
 * Edit a reagent lot's number, vendor barcode and expiration date.
 *
 * After QC approval the lot number and expiry are locked for techs, and a
 * supervisor changing them must say why (the server enforces both; this form
 * only shows the matching fields).
 */
import { useState, type FormEvent } from "react";
import api from "../api/client";
import type { Lot } from "../api/types";
import { errorDetail } from "../utils/supplies";
import { Modal } from "./Modal";

interface Props {
  lot: Lot;
  /** Supervisor or above: may change an approved lot's number and expiry. */
  canEdit: boolean;
  onClose: () => void;
  /** Called after the server saved the change. */
  onSaved: () => void;
  /** Shows the server's error where the page reports errors. */
  onError: (message: string) => void;
  /** Clears the page's previous message before saving. */
  onSubmitStart: () => void;
}

/** The Edit Lot popup. */
export default function EditLotModal({ lot, canEdit, onClose, onSaved, onError, onSubmitStart }: Props) {
  const [form, setForm] = useState({
    lot_number: lot.lot_number,
    vendor_barcode: lot.vendor_barcode || "",
    expiration_date: lot.expiration_date || "",
    reason: "",
  });
  const [loading, setLoading] = useState(false);

  const approved = lot.qc_status === "approved";
  const identityLocked = approved && !canEdit;
  const needsReason = approved && canEdit && (
    form.lot_number !== lot.lot_number ||
    form.expiration_date !== (lot.expiration_date || "")
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    onSubmitStart();
    setLoading(true);
    try {
      await api.patch(`/lots/${lot.id}`, {
        lot_number: form.lot_number,
        vendor_barcode: form.vendor_barcode || null,
        expiration_date: form.expiration_date || null,
        reason: needsReason ? form.reason.trim() : null,
      });
      onSaved();
    } catch (err) {
      onError(errorDetail(err, "Failed to update lot"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel="Edit lot">
      <div className="modal-content">
        <h2>Edit Lot</h2>
        <form onSubmit={handleSubmit} style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <div className="form-group">
            <label>Lot Number</label>
            <input
              value={form.lot_number}
              onChange={(e) => setForm({ ...form, lot_number: e.target.value })}
              required
              disabled={identityLocked}
            />
          </div>
          <div className="form-group">
            <label>Vendor Barcode</label>
            <input
              value={form.vendor_barcode}
              onChange={(e) => setForm({ ...form, vendor_barcode: e.target.value })}
            />
          </div>
          <div className="form-group">
            <label>Expiration Date</label>
            <input
              type="date"
              value={form.expiration_date}
              onChange={(e) => setForm({ ...form, expiration_date: e.target.value })}
              disabled={identityLocked}
            />
          </div>
          {identityLocked && (
            <p className="field-hint">
              This lot has passed QC, so only a supervisor can change its lot number or expiration date.
            </p>
          )}
          {needsReason && (
            <div className="form-group">
              <label>Reason for change</label>
              <input
                value={form.reason}
                onChange={(e) => setForm({ ...form, reason: e.target.value })}
                placeholder="e.g., Label misread at receiving"
                maxLength={500}
                required
              />
            </div>
          )}
          <div className="action-btns" style={{ marginTop: "0.5rem" }}>
            <button type="submit" disabled={loading}>
              {loading ? "Saving..." : "Save Changes"}
            </button>
            <button type="button" className="btn-secondary" onClick={() => onClose()}>
              Cancel
            </button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
