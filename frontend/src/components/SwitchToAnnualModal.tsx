/** Dialog in Billing for a lab paying monthly that wants to pay yearly instead. */

import { useState } from "react";
import { Calendar } from "lucide-react";
import { Modal } from "./Modal";
import api from "../api/client";
import { STANDARD_YEARLY, STANDARD_YEARLY_SAVINGS, usd } from "../utils/pricing";
import { errorDetail } from "../utils/supplies";

interface SwitchToAnnualModalProps {
  onClose: () => void;
  onSuccess: () => void;
}

/** Confirms moving a monthly Standard subscription to yearly billing, charged to the card today. */
export default function SwitchToAnnualModal({ onClose, onSuccess }: SwitchToAnnualModalProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleConfirm = async () => {
    setLoading(true);
    setError(null);
    try {
      await api.post("/labs/billing/switch-to-annual");
      onSuccess();
    } catch (err) {
      setError(errorDetail(err, "Could not switch to yearly billing."));
      setLoading(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel="Switch to yearly billing">
      <div className="modal-content" style={{ maxWidth: 480 }}>
        <h2><Calendar size={20} style={{ verticalAlign: -3, marginRight: 6 }} />Switch to Yearly Billing</h2>
        <p className="text-muted" style={{ margin: "8px 0 16px" }}>
          Your card will be charged {usd(STANDARD_YEARLY)} today, less a credit for the unused part of this month.
          Your plan then renews once a year from today, saving {usd(STANDARD_YEARLY_SAVINGS)} a year compared with monthly billing.
        </p>
        {error && <div className="form-error" style={{ marginTop: 12 }}>{error}</div>}
        <div style={{ marginTop: 16, display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <button type="button" className="btn-secondary" onClick={onClose} disabled={loading}>Cancel</button>
          <button type="button" className="btn-primary" onClick={handleConfirm} disabled={loading}>
            {loading ? <>Switching... <span className="spinner" /></> : "Switch to Yearly"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
