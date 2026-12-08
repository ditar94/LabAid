/** Terms of Use in a dialog, so someone signing up can read them without leaving the form. */

import { X } from "lucide-react";
import { Modal } from "./Modal";
import TermsContent from "./TermsContent";
import { TERMS_EFFECTIVE_DATE } from "../utils/legal";

/** Show the Terms of Use with their effective date and a close button. */
export default function TermsModal({ onClose }: { onClose: () => void }) {
  return (
    <Modal onClose={onClose} ariaLabel="Terms of Use">
      <div className="terms-modal">
        <div className="terms-modal-header">
          <div>
            <h1>Terms of Use</h1>
            <p className="terms-effective">Effective Date: {TERMS_EFFECTIVE_DATE}</p>
          </div>
          <button className="terms-modal-close" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </div>

        <div className="terms-content">
          <TermsContent />
        </div>
      </div>
    </Modal>
  );
}
