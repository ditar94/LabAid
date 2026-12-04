/**
 * The popups for archiving a reagent lot: the "it still has sealed vials"
 * warning and the archive note prompt. Driven by `useLotArchiveFlow`.
 */
import { Modal } from "./Modal";
import type { LotArchiveFlow } from "../hooks/useLotArchiveFlow";

/** Renders whichever archive popup the flow has open. */
export default function LotArchiveDialogs({ flow }: { flow: LotArchiveFlow }) {
  const { warning, prompt } = flow;
  return (
    <>
      {warning && (
        <Modal onClose={() => flow.setWarning(null)} ariaLabel="Archive lot warning">
          <div className="modal-content">
            <h2>Archive Lot {warning.lotNumber}?</h2>
            <p className="page-desc" style={{ color: "var(--warning-500)" }}>
              This lot still has <strong>{warning.sealedCount}</strong> sealed vial{warning.sealedCount === 1 ? "" : "s"} available and is not expired.
            </p>
            <p className="page-desc">
              Are you sure you want to archive this lot? Archived lots will no longer appear in storage grids.
            </p>
            <div className="action-btns" style={{ marginTop: "1rem" }}>
              <button className="btn-danger" onClick={flow.continueFromWarning}>
                Yes, Continue to Archive
              </button>
              <button
                className="btn-secondary"
                onClick={() => flow.setWarning(null)}
              >
                Cancel
              </button>
            </div>
          </div>
        </Modal>
      )}
      {prompt && (
        <Modal onClose={() => flow.setPrompt(null)} ariaLabel="Archive lot">
          <div className="modal-content">
            <h2>Archive Lot {prompt.lotNumber}</h2>
            <p className="page-desc">
              Add an optional note about why this lot is being archived.
            </p>
            <div className="form-group">
              <label>Archive Note (optional)</label>
              <textarea
                value={flow.note}
                onChange={(e) => flow.setNote(e.target.value)}
                rows={3}
                placeholder='e.g., "QC Failed"'
              />
            </div>
            <div className="action-btns" style={{ marginTop: "1rem" }}>
              <button
                className="btn-danger"
                onClick={() => flow.archive(prompt.lotId, flow.note.trim() || undefined)}
                disabled={flow.loading}
              >
                {flow.loading ? "Archiving..." : "Archive Lot"}
              </button>
              <button
                className="btn-secondary"
                onClick={() => flow.setPrompt(null)}
              >
                Cancel
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
