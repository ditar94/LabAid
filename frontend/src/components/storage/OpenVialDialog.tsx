/** Dialog shown when a user taps a vial in a storage grid, to open it or mark it used up. */

import { useState } from "react";
import type { StorageCell } from "../../api/types";
import type { OpenConfirm } from "../../hooks/useVialActions";
import { Modal } from "../Modal";
import { antibodyLabel, formatDate, todayISO } from "../../utils/format";

interface Props {
  cell: StorageCell;
  loading: boolean;
  onConfirm: (force: boolean, qcOverrideReason?: string) => void;
  onDeplete?: () => void;
  onCancel: () => void;
  olderLotWarning?: string | null;
  /** A confirmation the server asked for that the checks below didn't catch. */
  confirm?: OpenConfirm | null;
}

/**
 * Confirm opening a vial, with the checks a lab needs before a vial is used.
 *
 * A vial from a lot that failed QC can't be opened. A lot still awaiting QC or past expiry
 * needs a confirmation, and opening before QC also needs a reason, since that bypasses QC and
 * is kept in the audit log. An older lot still in stock is called out so the lab uses it
 * first.
 */
export default function OpenVialDialog({
  cell,
  loading,
  onConfirm,
  onDeplete,
  onCancel,
  olderLotWarning,
  confirm,
}: Props) {
  const [qcReason, setQcReason] = useState("");
  const vial = cell.vial;
  if (!vial) return null;

  const isOpened = vial.status === "opened";

  // A failed lot is never usable; pending QC and expired lots need the user to confirm.
  const qcFailed = !isOpened && vial.qc_status === "failed";
  const needsQcWarning =
    !isOpened && !qcFailed && !!vial.qc_status && vial.qc_status !== "approved";
  const lotExpired =
    !isOpened && !!vial.expiration_date && vial.expiration_date < todayISO();
  const needsConfirm = needsQcWarning || lotExpired || !!confirm;
  // Opening a lot that hasn't passed QC bypasses QC, so the lab wants to know why
  const needsQcReason = needsQcWarning || confirm?.check === "qc_pending";

  return (
    <Modal onClose={onCancel} ariaLabel="Vial action">
      <div className="open-vial-dialog">
        <h3>
          {antibodyLabel({
            name: vial.antibody_name,
            target: vial.antibody_target,
            fluorochrome: vial.antibody_fluorochrome,
          })}
        </h3>
        <p>
          Lot: {vial.lot_number}{cell.label ? ` | Cell: ${cell.label}` : ""} | Status: {vial.status}
        </p>

        {olderLotWarning && !isOpened && (
          <div className="older-lot-warning" style={{ marginBottom: "var(--space-sm)" }}>
            <p><strong>{olderLotWarning}</strong></p>
          </div>
        )}

        {qcFailed && (
          <div className="qc-confirm-warning">
            This lot failed QC and can't be used.
          </div>
        )}

        {needsQcWarning && (
          <div className="qc-confirm-warning">
            This lot hasn't been approved yet (QC: {vial.qc_status}).
          </div>
        )}

        {confirm && !needsQcWarning && !lotExpired && (
          <div className="qc-confirm-warning">{confirm.message}</div>
        )}

        {lotExpired && (
          <div className="qc-confirm-warning">
            This lot expired on {formatDate(`${vial.expiration_date}T00:00:00`)}. Opening it is recorded in the audit log.
          </div>
        )}

        {needsQcReason && (
          <div className="form-group">
            <label>Reason for opening before QC approval</label>
            <input
              value={qcReason}
              onChange={(e) => setQcReason(e.target.value)}
              placeholder="e.g., Running the lot-to-lot comparison"
              maxLength={500}
            />
          </div>
        )}

        <div className="action-btns">
          {isOpened && onDeplete ? (
            <button
              className="btn-danger"
              onClick={onDeplete}
              disabled={loading}
            >
              {loading ? "Depleting..." : "Deplete"}
            </button>
          ) : qcFailed ? null : (
            <button
              className={needsConfirm || olderLotWarning ? "btn-danger" : "btn-success"}
              onClick={() => onConfirm(needsConfirm, needsQcReason ? qcReason.trim() : undefined)}
              disabled={loading || (needsQcReason && !qcReason.trim())}
            >
              {loading ? "Opening..." : needsConfirm || olderLotWarning ? "Open Anyway" : "Open Vial"}
            </button>
          )}
          <button className="btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </div>
    </Modal>
  );
}
