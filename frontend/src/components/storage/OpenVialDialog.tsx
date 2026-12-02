import type { StorageCell } from "../../api/types";
import { Modal } from "../Modal";
import { formatDate, todayISO } from "../../utils/format";

interface Props {
  cell: StorageCell;
  loading: boolean;
  onConfirm: (force: boolean) => void;
  onDeplete?: () => void;
  onCancel: () => void;
  olderLotWarning?: string | null;
  /** A confirmation the server asked for that the checks below didn't catch. */
  confirmMessage?: string | null;
}

export default function OpenVialDialog({
  cell,
  loading,
  onConfirm,
  onDeplete,
  onCancel,
  olderLotWarning,
  confirmMessage,
}: Props) {
  const vial = cell.vial;
  if (!vial) return null;

  const isOpened = vial.status === "opened";

  // A failed lot is never usable; pending QC and expired lots need the user to confirm.
  const qcFailed = !isOpened && vial.qc_status === "failed";
  const needsQcWarning =
    !isOpened && !qcFailed && !!vial.qc_status && vial.qc_status !== "approved";
  const lotExpired =
    !isOpened && !!vial.expiration_date && vial.expiration_date < todayISO();
  const needsConfirm = needsQcWarning || lotExpired || !!confirmMessage;

  return (
    <Modal onClose={onCancel} ariaLabel="Vial action">
      <div className="open-vial-dialog">
        <h3>{vial.antibody_target} - {vial.antibody_fluorochrome}</h3>
        <p>
          Lot: {vial.lot_number} | Cell: {cell.label} | Status: {vial.status}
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

        {confirmMessage && !needsQcWarning && !lotExpired && (
          <div className="qc-confirm-warning">{confirmMessage}</div>
        )}

        {lotExpired && (
          <div className="qc-confirm-warning">
            This lot expired on {formatDate(`${vial.expiration_date}T00:00:00`)}. Opening it is recorded in the audit log.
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
              onClick={() => onConfirm(needsConfirm)}
              disabled={loading}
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
