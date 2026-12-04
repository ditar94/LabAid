/**
 * The popups behind a reagent lot's QC decision: confirm approval (with an
 * optional note), fail with a required reason, the "QC document required"
 * notice, and the lot's documents popup. Driven by `useLotQcFlow`.
 */
import DocumentModal from "./DocumentModal";
import { Modal } from "./Modal";
import type { LotQcFlow } from "../hooks/useLotQcFlow";

interface Props {
  flow: LotQcFlow;
  /** The lab setting that makes a QC document mandatory before approval. */
  qcDocRequired: boolean;
  /** Refresh whatever lists show the lot's documents or status. */
  onChanged: () => void;
}

/** Renders whichever QC or documents popup the flow has open. */
export default function LotQcDialogs({ flow, qcDocRequired, onChanged }: Props) {
  const { docLot, blockedLot, confirmLot, failLot } = flow;
  return (
    <>
      {docLot && (
        <DocumentModal
          lot={docLot}
          qcDocRequired={qcDocRequired}
          onClose={flow.closeDocs}
          onDocumentsChange={onChanged}
          onUpload={() => {
            onChanged();
            flow.closeDocs();
          }}
          onUploadAndApprove={flow.approveAfterUpload ? () => flow.approveAfterDocUpload(docLot) : undefined}
        />
      )}
      {blockedLot && (
        <Modal onClose={() => flow.setBlockedLot(null)} ariaLabel="QC document required">
          <div className="modal-content">
            <h2>QC Document Required</h2>
            <p>
              Your lab requires a QC verification document to be uploaded before a lot can be approved.
              Please upload a QC document for Lot <strong>{blockedLot.lot_number}</strong>.
            </p>
            <div className="action-btns" style={{ marginTop: "1rem" }}>
              <button onClick={flow.continueToUpload}>
                Continue
              </button>
              <button className="btn-secondary" onClick={() => flow.setBlockedLot(null)}>
                Cancel
              </button>
            </div>
          </div>
        </Modal>
      )}
      {confirmLot && (
        <Modal onClose={() => flow.setConfirmLot(null)} ariaLabel="Confirm QC approval">
          <div className="modal-content">
            <h2>Approve QC for Lot {confirmLot.lot_number}?</h2>
            <p className="page-desc">
              This will mark the lot as QC approved. This action is recorded in the audit log.
            </p>
            <div className="form-group">
              <label>Note (optional)</label>
              <textarea
                placeholder="e.g., Lot-to-lot comparison within limits"
                value={flow.note}
                onChange={(e) => flow.setNote(e.target.value)}
                rows={2}
                maxLength={1000}
              />
            </div>
            {flow.error && <p className="error">{flow.error}</p>}
            <div className="action-btns" style={{ marginTop: "var(--space-lg)" }}>
              <button className="btn-chip btn-chip-success" onClick={() => flow.updateQc(confirmLot, "approved")}>
                Approve
              </button>
              <button className="btn-secondary" onClick={() => flow.setConfirmLot(null)}>Cancel</button>
            </div>
          </div>
        </Modal>
      )}
      {failLot && (
        <Modal onClose={() => flow.setFailLot(null)} ariaLabel="Fail QC">
          <div className="modal-content">
            <h2>Fail QC for Lot {failLot.lot_number}?</h2>
            <p className="page-desc">
              Vials from a failed lot can't be opened. The reason is recorded in the audit log.
            </p>
            <div className="form-group">
              <label>Reason</label>
              <textarea
                placeholder="e.g., MFI shifted outside the acceptance range"
                value={flow.note}
                onChange={(e) => flow.setNote(e.target.value)}
                rows={3}
                maxLength={1000}
              />
            </div>
            {flow.error && <p className="error">{flow.error}</p>}
            <div className="action-btns" style={{ marginTop: "var(--space-lg)" }}>
              <button
                className="btn-danger"
                disabled={!flow.note.trim()}
                onClick={() => flow.updateQc(failLot, "failed")}
              >
                Fail QC
              </button>
              <button className="btn-secondary" onClick={() => flow.setFailLot(null)}>Cancel</button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
