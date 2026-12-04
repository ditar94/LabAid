/** Add a site popup: names a new sister lab and says what it adds to the paying lab's bill. */

import { useState } from "react";
import { Building2 } from "lucide-react";
import { Modal } from "./Modal";
import api from "../api/client";
import { SITE_MONTHLY, SITE_YEARLY, usd } from "../utils/pricing";
import { errorDetail } from "../utils/supplies";

interface AddSiteModalProps {
  /** The lab whose subscription pays for the new site. */
  payerName: string;
  billingStatus: string;
  billingInterval: "year" | "month";
  invoiceBilled: boolean;
  onClose: () => void;
  onAdded: (labId: string, labName: string) => void;
}

/** What adding a site costs, said the way the paying lab will see it on their bill. */
function chargeNote({ payerName, billingStatus, billingInterval, invoiceBilled }: AddSiteModalProps): string {
  const price = billingInterval === "month" ? `${usd(SITE_MONTHLY)} a month` : `${usd(SITE_YEARLY)} a year`;
  if (billingStatus === "trial") {
    return `Free during your trial. After that, each extra site adds ${usd(SITE_YEARLY)} a year (${usd(SITE_MONTHLY)} a month on monthly billing) to ${payerName}'s subscription.`;
  }
  const today = invoiceBilled
    ? "You'll get an invoice today for the time left until your next renewal."
    : "Your card is charged today for the time left until your next renewal.";
  return `This adds ${price} to ${payerName}'s subscription. ${today}`;
}

/** Names a new sister site and adds it, billed with the paying lab. */
export default function AddSiteModal(props: AddSiteModalProps) {
  const { onClose, onAdded } = props;
  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const { data } = await api.post<{ lab_id: string; lab_name: string }>("/organizations/sites", { name: name.trim() });
      onAdded(data.lab_id, data.lab_name);
    } catch (err) {
      setError(errorDetail(err, "Could not add the site."));
      setSaving(false);
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel="Add a site">
      <form className="modal-content" style={{ maxWidth: 480 }} onSubmit={handleSubmit}>
        <h2><Building2 size={20} style={{ verticalAlign: -3, marginRight: 6 }} />Add a Site</h2>
        <p className="text-muted" style={{ margin: "8px 0 16px" }}>
          A site is another location with its own staff, inventory and QC records. It starts with this
          lab's settings, you'll be its admin, and you can switch between sites from the menu.
        </p>
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <label htmlFor="site-name" className="form-label">Site name</label>
          <input
            id="site-name"
            className="form-input"
            value={name}
            maxLength={200}
            autoFocus
            placeholder="e.g. Riverside North Campus"
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <p className="text-muted" style={{ marginTop: 12 }}>{chargeNote(props)}</p>
        {error && <div className="form-error" style={{ marginTop: 12 }}>{error}</div>}
        <div style={{ marginTop: 16, display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <button type="button" className="btn-secondary" onClick={onClose} disabled={saving}>Cancel</button>
          <button type="submit" className="btn-primary" disabled={saving || !name.trim()}>
            {saving ? <>Adding... <span className="spinner" /></> : "Add Site"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
