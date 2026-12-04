/**
 * Subscribe dialog: pick Standard or Enterprise, yearly or monthly, then pay by card through
 * Stripe or ask for an invoice.
 */

import { useEffect, useState } from "react";
import { CreditCard, FileText, ArrowLeft, Check } from "lucide-react";
import { Modal } from "./Modal";
import { useAuth } from "../context/AuthContext";
import api from "../api/client";
import { type BillingInterval, ENTERPRISE_FEATURES, ENTERPRISE_YEARLY, STANDARD_MONTHLY, STANDARD_YEARLY, STANDARD_YEARLY_SAVINGS, perMonth, usd } from "../utils/pricing";

type PlanTier = "standard" | "enterprise";
type ModalStep = "tier" | "choice" | "invoice-details";

interface PaymentChoiceModalProps {
  onClose: () => void;
  onSuccess?: () => void;
  skipTierSelection?: boolean;
}

const PLAN_INFO: Record<PlanTier, { name: string; yearly: number; features: string[] }> = {
  standard: {
    name: "LabAid Standard",
    yearly: STANDARD_YEARLY,
    features: [
      "Barcode scanning on any device",
      "Full vial lifecycle tracking",
      "Expiration tracking & alerts",
      "Visual storage grid mapping",
      "Immutable audit trail",
      "Compliance reports & PDF export",
      "Role-based access control",
      "Email support",
    ],
  },
  enterprise: {
    name: "LabAid Enterprise",
    yearly: ENTERPRISE_YEARLY,
    features: ENTERPRISE_FEATURES,
  },
};

/**
 * Walk an admin through choosing a plan and how to pay.
 *
 * Card sends them to Stripe Checkout. Invoice collects the billing address Stripe puts on the
 * invoice. Invoice is offered only for yearly billing, and not to a lab whose last invoice
 * went unpaid.
 */
export default function PaymentChoiceModal({ onClose, onSuccess, skipTierSelection }: PaymentChoiceModalProps) {
  const { user, labSettings, labName } = useAuth();
  const isTrial = labSettings?.billing_status === "trial";
  const invoiceBlocked = labSettings?.cancellation_reason === "invoice_uncollectible";
  const [loading, setLoading] = useState<"card" | "invoice" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [step, setStep] = useState<ModalStep>(skipTierSelection ? "choice" : "tier");
  const [planTier, setPlanTier] = useState<PlanTier>("standard");
  const [billingInterval, setBillingInterval] = useState<BillingInterval>("year");
  const monthly = billingInterval === "month";
  const [invoiceEmail, setInvoiceEmail] = useState(user?.email || "");
  const [businessName, setBusinessName] = useState(labName || "");
  const [addressLine1, setAddressLine1] = useState("");
  const [addressLine2, setAddressLine2] = useState("");
  const [city, setCity] = useState("");
  const [state, setState] = useState("");
  const [postalCode, setPostalCode] = useState("");
  const [country, setCountry] = useState("US");
  const [phone, setPhone] = useState("");
  const [prefillLoaded, setPrefillLoaded] = useState(false);

  useEffect(() => {
    if (prefillLoaded) return;
    let cancelled = false;
    api.get("/labs/billing/customer-info").then(({ data }) => {
      if (cancelled) return;
      if (data.billing_email) setInvoiceEmail(data.billing_email);
      if (data.business_name) setBusinessName(data.business_name);
      if (data.address_line1) setAddressLine1(data.address_line1);
      if (data.address_line2) setAddressLine2(data.address_line2);
      if (data.city) setCity(data.city);
      if (data.state) setState(data.state);
      if (data.postal_code) setPostalCode(data.postal_code);
      if (data.country) setCountry(data.country);
      if (data.phone) setPhone(data.phone);
    }).catch(() => {}).finally(() => { if (!cancelled) setPrefillLoaded(true); });
    return () => { cancelled = true; };
  }, [prefillLoaded]);

  const handleCard = async () => {
    setLoading("card");
    setError(null);
    try {
      const { data } = await api.post<{ url: string }>("/labs/billing/checkout", {
        success_url: `${window.location.origin}/billing?billing=success`,
        cancel_url: `${window.location.origin}/billing`,
        plan_tier: skipTierSelection ? undefined : planTier,
        billing_interval: billingInterval,
      });
      window.location.href = data.url;
    } catch (err: any) {
      setError(err.response?.data?.detail || "Could not start checkout. Please try again.");
      setLoading(null);
    }
  };

  const handleInvoice = async () => {
    setLoading("invoice");
    setError(null);
    try {
      await api.post("/labs/billing/invoice", {
        billing_email: invoiceEmail,
        plan_tier: skipTierSelection ? undefined : planTier,
        business_name: businessName || undefined,
        address_line1: addressLine1 || undefined,
        address_line2: addressLine2 || undefined,
        city: city || undefined,
        state: state || undefined,
        postal_code: postalCode || undefined,
        country: country || undefined,
        phone: phone || undefined,
      });
      onSuccess?.();
      onClose();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Could not create invoice subscription. Please try again.");
      setLoading(null);
    }
  };

  const selectedPlan = PLAN_INFO[planTier];
  const selectedPrice = monthly ? `${usd(STANDARD_MONTHLY)}/month` : `${usd(selectedPlan.yearly)}/year`;

  // Enterprise is sold yearly only, so choosing monthly falls back to Standard.
  const chooseInterval = (next: BillingInterval) => {
    setBillingInterval(next);
    if (next === "month") setPlanTier("standard");
  };

  return (
    <Modal onClose={onClose} ariaLabel="Choose payment method">
      <div className="modal-content" style={{ maxWidth: step === "tier" ? 580 : step === "invoice-details" ? 540 : 480 }}>
        {step === "tier" && (
          <>
            <h2>Choose Your Plan</h2>
            <p className="text-muted" style={{ margin: "8px 0 20px" }}>
              Select the plan that's right for your lab.
            </p>
            <div className="view-toggle billing-interval-toggle" role="radiogroup" aria-label="Billing interval">
              <button
                type="button"
                role="radio"
                aria-checked={!monthly}
                className={`view-toggle-btn${!monthly ? " active" : ""}`}
                onClick={() => chooseInterval("year")}
              >
                Yearly &middot; save {usd(STANDARD_YEARLY_SAVINGS)}
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={monthly}
                className={`view-toggle-btn${monthly ? " active" : ""}`}
                onClick={() => chooseInterval("month")}
              >
                Monthly
              </button>
            </div>
            <div className="plan-selector">
              {(["standard", "enterprise"] as PlanTier[]).map((tier) => {
                const plan = PLAN_INFO[tier];
                const disabled = tier === "enterprise" && monthly;
                return (
                  <button
                    key={tier}
                    className={`plan-option${planTier === tier ? " plan-option--selected" : ""}`}
                    onClick={() => !disabled && setPlanTier(tier)}
                    disabled={disabled}
                    type="button"
                  >
                    <strong>{plan.name}</strong>
                    <div className="plan-option-price">
                      {monthly && tier === "standard" ? usd(STANDARD_MONTHLY) : perMonth(plan.yearly)}/mo
                    </div>
                    <div className="text-muted" style={{ fontSize: "var(--text-sm)" }}>
                      {!monthly
                        ? `${usd(plan.yearly)} billed yearly`
                        : tier === "standard" ? "Billed monthly, cancel anytime" : "Billed yearly only"}
                    </div>
                    <ul className="plan-option-features">
                      {plan.features.map((f) => (
                        <li key={f}><Check size={14} /> {f}</li>
                      ))}
                    </ul>
                  </button>
                );
              })}
            </div>
            {error && <div className="form-error" style={{ marginTop: 12 }}>{error}</div>}
            <div style={{ marginTop: 16, display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button className="btn-secondary" onClick={onClose}>Cancel</button>
              <button className="btn-primary" onClick={() => { setStep("choice"); setError(null); }}>
                Continue
              </button>
            </div>
          </>
        )}

        {step === "choice" && (
          <>
            <h2>Choose Payment Method</h2>
            {!skipTierSelection && (
              <p className="text-muted" style={{ margin: "8px 0 4px", fontWeight: 500 }}>
                {selectedPlan.name} &middot; {selectedPrice}
              </p>
            )}
            <p className="text-muted" style={{ margin: "8px 0 20px" }}>
              Select how you'd like to pay for your LabAid subscription.
            </p>
            <div className="payment-options">
              <button
                className="payment-option"
                onClick={handleCard}
                disabled={loading !== null}
              >
                <CreditCard size={28} />
                <strong>Pay Now</strong>
                <span className="text-muted">
                  {isTrial
                    ? "Pay by credit or debit card. Your trial will end and billing starts immediately."
                    : "Pay by credit or debit card via Stripe's secure checkout."}
                </span>
                {loading === "card" && <span className="spinner" />}
              </button>
              <button
                className="payment-option"
                onClick={() => { setStep("invoice-details"); setError(null); }}
                disabled={loading !== null || invoiceBlocked || monthly}
              >
                <FileText size={28} />
                <strong>Pay by Invoice</strong>
                <span className="text-muted">
                  {invoiceBlocked
                    ? "Unavailable — a previous invoice was not paid."
                    : monthly
                      ? "Available on yearly billing. Go back to choose yearly."
                    : isTrial
                      ? "Receive a net-30 invoice. Billing starts immediately."
                      : "Receive a net-30 invoice. Pay by card, ACH, or check."}
                </span>
              </button>
            </div>
            {error && <div className="form-error" style={{ marginTop: 12 }}>{error}</div>}
            <div style={{ marginTop: 16, display: "flex", gap: 8, justifyContent: "flex-end" }}>
              {!skipTierSelection && (
                <button
                  className="btn-secondary"
                  onClick={() => { setStep("tier"); setError(null); }}
                  disabled={loading !== null}
                >
                  <ArrowLeft size={16} /> Back
                </button>
              )}
              <button className="btn-secondary" onClick={onClose} disabled={loading !== null}>Cancel</button>
            </div>
          </>
        )}

        {step === "invoice-details" && (
          <>
            <h2>Billing Details</h2>
            <p className="text-muted" style={{ margin: "8px 0 16px" }}>
              Enter your billing information. We'll send a net-30 invoice to the email below.
            </p>
            <form onSubmit={(e) => { e.preventDefault(); handleInvoice(); }} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="form-group">
                <label>Billing Email</label>
                <input type="email" value={invoiceEmail} onChange={(e) => setInvoiceEmail(e.target.value)} required autoFocus />
              </div>
              <div className="form-group">
                <label>Business Name</label>
                <input type="text" value={businessName} onChange={(e) => setBusinessName(e.target.value)} required />
              </div>
              <div className="form-group">
                <label>Address Line 1</label>
                <input type="text" value={addressLine1} onChange={(e) => setAddressLine1(e.target.value)} required />
              </div>
              <div className="form-group">
                <label>Address Line 2 <span className="label-optional">(optional)</span></label>
                <input type="text" value={addressLine2} onChange={(e) => setAddressLine2(e.target.value)} />
              </div>
              <div className="form-row">
                <div className="form-group">
                  <label>City</label>
                  <input type="text" value={city} onChange={(e) => setCity(e.target.value)} required />
                </div>
                <div className="form-group">
                  <label>State / Province</label>
                  <input type="text" value={state} onChange={(e) => setState(e.target.value)} required />
                </div>
              </div>
              <div className="form-row">
                <div className="form-group">
                  <label>ZIP / Postal Code</label>
                  <input type="text" value={postalCode} onChange={(e) => setPostalCode(e.target.value)} required />
                </div>
                <div className="form-group">
                  <label>Country</label>
                  <select value={country} onChange={(e) => setCountry(e.target.value)} required>
                    <option value="US">United States</option>
                    <option value="CA">Canada</option>
                    <option value="GB">United Kingdom</option>
                    <option value="AU">Australia</option>
                    <option value="DE">Germany</option>
                    <option value="FR">France</option>
                    <option value="JP">Japan</option>
                    <option value="KR">South Korea</option>
                    <option value="IN">India</option>
                    <option value="BR">Brazil</option>
                    <option value="MX">Mexico</option>
                    <option value="IL">Israel</option>
                    <option value="SG">Singapore</option>
                    <option value="CH">Switzerland</option>
                    <option value="NL">Netherlands</option>
                    <option value="SE">Sweden</option>
                    <option value="DK">Denmark</option>
                    <option value="NO">Norway</option>
                    <option value="NZ">New Zealand</option>
                    <option value="IE">Ireland</option>
                  </select>
                </div>
              </div>
              <div className="form-group">
                <label>Phone <span className="label-optional">(optional)</span></label>
                <input type="tel" value={phone} onChange={(e) => setPhone(e.target.value)} />
              </div>
              {error && <div className="form-error">{error}</div>}
              <div style={{ marginTop: 4, display: "flex", gap: 8, justifyContent: "flex-end" }}>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => { setStep("choice"); setError(null); }}
                  disabled={loading !== null}
                >
                  <ArrowLeft size={16} /> Back
                </button>
                <button type="submit" className="btn-primary" disabled={loading !== null || !invoiceEmail || !businessName || !addressLine1 || !city || !state || !postalCode}>
                  Send Invoice {loading === "invoice" && <span className="spinner" />}
                </button>
              </div>
            </form>
          </>
        )}
      </div>
    </Modal>
  );
}
