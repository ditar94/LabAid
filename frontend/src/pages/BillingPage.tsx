/** Billing page: plan, payment method, extra sites, checkout and upgrades for the lab admin. */

import { lazy, Suspense, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { Building2, CreditCard, Calendar, Mail, Clock, Check, ShieldCheck, ExternalLink, AlertTriangle, FileText, Sparkles } from "lucide-react";
import api from "../api/client";
import { useToast } from "../context/ToastContext";
import { useAuth } from "../context/AuthContext";
import { ENTERPRISE_FEATURES, ENTERPRISE_YEARLY, SITE_MONTHLY, SITE_YEARLY, STANDARD_MONTHLY, STANDARD_YEARLY, STANDARD_YEARLY_SAVINGS, perMonth, usd } from "../utils/pricing";

const PaymentChoiceModal = lazy(() => import("../components/PaymentChoiceModal"));
const EnterpriseUpgradeModal = lazy(() => import("../components/EnterpriseUpgradeModal"));
const SwitchToInvoiceModal = lazy(() => import("../components/SwitchToInvoiceModal"));
const SwitchToAnnualModal = lazy(() => import("../components/SwitchToAnnualModal"));

interface BillingStatus {
  billing_status: string;
  trial_ends_at: string | null;
  has_subscription: boolean;
  billing_email: string | null;
  plan_name: string;
  current_period_start: number | null;
  current_period_end: number | null;
  subscribed_at: number | null;
  collection_method: string | null;
  cancel_at_period_end?: boolean;
  latest_invoice_status: string | null;
  cancellation_reason?: string | null;
  plan_tier?: string;
  billing_interval?: "year" | "month";
  billed_with_lab_name?: string | null;
  extra_sites?: string[];
}

const CANCELLATION_MESSAGES: Record<string, string> = {
  trial_expired: "Your free trial has expired. Subscribe to continue using LabAid.",
  payment_failed: "Your subscription was cancelled due to a failed payment. Reactivate to restore full access.",
  customer_requested: "Your subscription was cancelled at your request. You can reactivate anytime.",
  invoice_uncollectible: "Your subscription was cancelled because the invoice was not paid. Reactivate to restore full access.",
  admin_manual: "Your subscription was cancelled by an administrator. Contact support for details.",
};

/** Format a Stripe timestamp (seconds, not milliseconds) as a short US date, or a dash when there is none. */
function formatDate(ts: number | null | undefined): string {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

/**
 * Name Stripe's collection method the way a lab admin knows it: an invoice paid within 30
 * days, or a card charged automatically. A lab on a free trial has none yet, which reads
 * better as words than as a bare dash.
 */
function paymentMethodLabel(method: string | null | undefined): string {
  if (method === "send_invoice") return "Invoice (net-30)";
  if (method === "charge_automatically") return "Card (auto-charge)";
  return method || "Not added yet";
}

/** The lab's billing status as shown on the badge; unknown statuses show as they are. */
function statusLabel(status: string): string {
  if (status === "trial") return "Trial";
  if (status === "active") return "Active";
  if (status === "invoice_pending") return "Invoice Pending";
  if (status === "past_due") return "Past Due";
  if (status === "cancelled") return "Cancelled";
  return status;
}

/**
 * Badge color for a billing status: green when paid, amber when payment is due, red when
 * cancelled, blue for a trial.
 */
function statusBadgeClass(status: string): string {
  if (status === "active") return "badge-success";
  if (status === "invoice_pending") return "badge-warning";
  if (status === "past_due") return "badge-warning";
  if (status === "cancelled") return "badge-danger";
  return "badge-info";
}

/** Whole days left until a Stripe timestamp, rounded up and never below zero, for the renewal countdown. */
function daysUntil(ts: number | null | undefined): number | null {
  if (!ts) return null;
  return Math.max(0, Math.ceil((ts * 1000 - Date.now()) / (1000 * 60 * 60 * 24)));
}

/** Billing is for lab admins; anyone else who opens the URL gets a plain notice. */
export default function BillingPage() {
  const { user } = useAuth();
  if (user?.role !== "lab_admin" && user?.role !== "super_admin") {
    return (
      <div>
        <div className="page-header">
          <h1>Billing</h1>
        </div>
        <p className="empty">Billing is only available to lab admins.</p>
      </div>
    );
  }
  return <BillingContent />;
}

/** The billing screen itself. Inside a site it only says which lab pays, with a button to switch there. */
function BillingContent() {
  const { addToast } = useToast();
  const { refreshUser, myLabs, switchLab } = useAuth();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const [showModal, setShowModal] = useState(false);
  const [showUpgradeModal, setShowUpgradeModal] = useState(false);
  const [showSwitchToInvoice, setShowSwitchToInvoice] = useState(false);
  const [showSwitchToAnnual, setShowSwitchToAnnual] = useState(false);
  const [paymentProcessing, setPaymentProcessing] = useState(searchParams.get("billing") === "success");

  const { data: billing, isLoading } = useQuery<BillingStatus>({
    queryKey: ["billing-status"],
    queryFn: () => api.get("/labs/billing/status").then((r) => r.data),
    refetchInterval: paymentProcessing ? 3000 : false,
  });

  useEffect(() => {
    if (!paymentProcessing || !billing) return;
    if (billing.billing_status === "active" || billing.billing_status === "invoice_pending") {
      setPaymentProcessing(false);
      setSearchParams({}, { replace: true });
      addToast("Payment confirmed! Your subscription is now active.", "success");
      refreshUser();
    }
  }, [billing, paymentProcessing, addToast, setSearchParams, refreshUser]);

  useEffect(() => {
    if (!paymentProcessing) return;
    const timer = setTimeout(() => {
      setPaymentProcessing(false);
      setSearchParams({}, { replace: true });
      queryClient.invalidateQueries({ queryKey: ["billing-status"] });
    }, 30_000);
    return () => clearTimeout(timer);
  }, [paymentProcessing, setSearchParams, queryClient]);

  const handlePortal = async () => {
    try {
      const { data } = await api.post<{ url: string }>("/labs/billing/portal", {
        return_url: `${window.location.origin}/billing`,
      });
      window.location.href = data.url;
    } catch (err: any) {
      addToast(err.response?.data?.detail || "Could not open billing portal.", "danger");
    }
  };

  const handleSubscribeSuccess = () => {
    addToast("Invoice subscription created! An invoice will be sent to your billing email.", "success");
    queryClient.invalidateQueries({ queryKey: ["billing-status"] });
    refreshUser();
  };

  if (isLoading) {
    return (
      <div>
        <div className="page-header"><h1>Billing</h1></div>
        <div className="skeleton" style={{ height: 200 }} />
      </div>
    );
  }

  if (!billing) {
    return (
      <div>
        <div className="page-header"><h1>Billing</h1></div>
        <p className="text-muted">Could not load billing information.</p>
      </div>
    );
  }

  if (billing.billed_with_lab_name) {
    const payerName = billing.billed_with_lab_name;
    const payerSeat = myLabs.find((l) => l.lab_name === payerName && l.role === "lab_admin");
    return (
      <div>
        <div className="page-header"><h1>Billing</h1></div>
        <div className="billing-plan-card">
          <div className="billing-plan-name billing-plan-name--wrap">
            <Building2 size={18} />
            Billed with {payerName}
            <span className={`badge ${statusBadgeClass(billing.billing_status)}`}>
              {statusLabel(billing.billing_status)}
            </span>
          </div>
          <p className="text-muted" style={{ margin: "8px 0 16px" }}>
            This site is part of {payerName}'s subscription. Invoices, payment method and plan changes are
            managed there.
          </p>
          {payerSeat && (
            <button className="btn-primary" onClick={() => switchLab(payerSeat.lab_id)}>
              Switch to {payerName}
            </button>
          )}
        </div>
      </div>
    );
  }

  const isTrial = billing.billing_status === "trial";
  const isActive = billing.billing_status === "active" || billing.billing_status === "invoice_pending";
  const isInvoicePending = billing.billing_status === "invoice_pending";
  const isPastDue = billing.billing_status === "past_due";
  const isCancelled = billing.billing_status === "cancelled";
  const isEnterprise = billing.plan_tier === "enterprise";
  const isMonthly = billing.billing_interval === "month";
  const canUpgrade = isActive && !isEnterprise && !billing.cancel_at_period_end;
  const canSwitchToAnnual = billing.billing_status === "active" && isMonthly && !billing.cancel_at_period_end;
  const currentPrice = isEnterprise
    ? `${usd(ENTERPRISE_YEARLY)}/year`
    : isMonthly ? `${usd(STANDARD_MONTHLY)}/month` : `${usd(STANDARD_YEARLY)}/year`;

  const trialExpired = isTrial && billing.trial_ends_at && new Date(billing.trial_ends_at) < new Date();
  const trialDaysLeft = isTrial && billing.trial_ends_at
    ? Math.max(0, Math.ceil((new Date(billing.trial_ends_at).getTime() - Date.now()) / (1000 * 60 * 60 * 24)))
    : null;

  const renewalDays = daysUntil(billing.current_period_end);

  const standardFeatures = [
    "Barcode scanning on any device",
    "Full vial lifecycle tracking",
    "Expiration tracking & alerts",
    "Visual storage grid mapping",
    "Immutable audit trail",
    "Compliance reports & PDF export",
    "QC document management",
    "Role-based access control",
    "Email support",
  ];

  const enterpriseFeatures = ENTERPRISE_FEATURES;

  const features = isEnterprise ? enterpriseFeatures : standardFeatures;

  return (
    <div>
      <div className="page-header">
        <h1>Billing</h1>
      </div>

      {paymentProcessing && (
        <div className="billing-message billing-message--info" style={{ marginBottom: 16 }}>
          <span className="spinner" style={{ marginRight: 8 }} />
          <span>Processing your payment... This may take a moment.</span>
        </div>
      )}

      <div className="billing-layout">
        {/* Trial / Cancelled — pricing card */}
        {(isTrial || isCancelled) && (
          <div className="billing-plan-card">
            <div className="billing-plan-header">
              <div>
                <div className="billing-plan-name">
                  LabAid Standard
                  <span className={`badge ${statusBadgeClass(billing.billing_status)}`}>
                    {statusLabel(billing.billing_status)}
                  </span>
                </div>
                <div className="billing-plan-price">
                  <span className="billing-plan-amount">{perMonth(STANDARD_YEARLY)}</span>
                  <span className="billing-plan-period">/month</span>
                </div>
                <div className="billing-plan-billed">
                  {usd(STANDARD_YEARLY)} billed yearly, or {usd(STANDARD_MONTHLY)} month to month &middot; Unlimited users
                </div>
              </div>
            </div>

            <ul className="billing-plan-features">
              {features.map((f) => (
                <li key={f}>
                  <Check size={16} className="billing-plan-check" />
                  {f}
                </li>
              ))}
            </ul>

            <div className="billing-plan-cta">
              <button className="btn-primary billing-plan-btn" onClick={() => setShowModal(true)}>
                {isCancelled ? "Reactivate Subscription" : "Subscribe Now"}
              </button>
            </div>

            {isTrial && (
              <div className="billing-message billing-message--info" style={{ marginTop: 16 }}>
                <Clock size={16} />
                <span>
                  {trialExpired
                    ? "Your free trial has expired. Subscribe to continue using LabAid."
                    : trialDaysLeft !== null
                      ? `${trialDaysLeft} day${trialDaysLeft !== 1 ? "s" : ""} remaining in your free trial${billing.trial_ends_at ? ` (ends ${new Date(billing.trial_ends_at).toLocaleDateString()})` : ""}.`
                      : "You're on a free trial. Subscribe to unlock uninterrupted access."}
                </span>
              </div>
            )}
            {isCancelled && (
              <div className="billing-message billing-message--danger" style={{ marginTop: 16 }}>
                <Clock size={16} />
                <span>{(billing.cancellation_reason && CANCELLATION_MESSAGES[billing.cancellation_reason]) || "Your subscription has been cancelled. Reactivate to restore full access."}</span>
              </div>
            )}
          </div>
        )}

        {/* Active / Past Due — redesigned */}
        {(isActive || isPastDue) && (<>
          {/* Status banner for past due or cancelling */}
          {isPastDue && (
            <div className="billing-message billing-message--warning">
              <AlertTriangle size={16} />
              <span>Your payment is past due. Please update your payment method to avoid service interruption.</span>
            </div>
          )}
          {isActive && billing.cancel_at_period_end && (
            <div className="billing-message billing-message--warning">
              <Clock size={16} />
              <span>Your subscription is set to cancel on {formatDate(billing.current_period_end)}. To keep your subscription, click Manage Billing.</span>
            </div>
          )}
          {isInvoicePending && (
            <div className="billing-message billing-message--info">
              <FileText size={16} />
              <span>
                {billing.latest_invoice_status === "open"
                  ? "Your invoice has been sent and is awaiting payment."
                  : billing.latest_invoice_status === "draft"
                    ? "Your invoice is being prepared and will be sent shortly."
                    : "Your invoice has been created and is awaiting payment."}
              </span>
            </div>
          )}
          {!isInvoicePending && isActive && billing.collection_method === "send_invoice" && billing.latest_invoice_status === "paid" && (
            <div className="billing-message billing-message--success">
              <Check size={16} />
              <span>Your invoice has been paid. Thank you!</span>
            </div>
          )}

          {/* Plan overview card */}
          <div className="billing-plan-card">
            <div className="billing-plan-header">
              <div className="billing-active-plan">
                <div className="billing-active-icon">
                  <ShieldCheck size={22} />
                </div>
                <div>
                  <div className="billing-plan-name">
                    {billing.plan_name}
                    <span className={`badge ${statusBadgeClass(billing.billing_status)}`}>
                      {statusLabel(billing.billing_status)}
                    </span>
                  </div>
                  <div className="billing-plan-billed">
                    {currentPrice} &middot; Unlimited users
                    {canSwitchToAnnual && (
                      <button className="btn-link" style={{ marginLeft: 8, fontSize: 13 }} onClick={() => setShowSwitchToAnnual(true)}>
                        Switch to yearly and save {usd(STANDARD_YEARLY_SAVINGS)}
                      </button>
                    )}
                  </div>
                </div>
              </div>
              <button className="btn-primary billing-portal-btn" onClick={handlePortal}>
                {isPastDue ? "Update Payment" : "Manage Billing"}
                <ExternalLink size={14} />
              </button>
            </div>

            {/* Renewal / next payment info */}
            {isActive && !billing.cancel_at_period_end && renewalDays !== null && (
              <div className="billing-renewal">
                <Clock size={14} />
                {renewalDays === 0
                  ? "Renews today"
                  : `Renews in ${renewalDays} day${renewalDays !== 1 ? "s" : ""}`}
                {billing.current_period_end && (
                  <span className="billing-renewal-date"> &middot; {formatDate(billing.current_period_end)}</span>
                )}
              </div>
            )}
          </div>

          {/* Details cards */}
          <div className="billing-cards-grid">
            {billing.current_period_start && billing.current_period_end && (
              <div className="billing-info-card">
                <div className="billing-info-icon"><Calendar size={18} /></div>
                <div className="billing-info-label">Current Period</div>
                <div className="billing-info-value">{formatDate(billing.current_period_start)} &ndash; {formatDate(billing.current_period_end)}</div>
              </div>
            )}
            {billing.current_period_end && (
              <div className="billing-info-card">
                <div className="billing-info-icon"><Clock size={18} /></div>
                <div className="billing-info-label">Next Payment</div>
                <div className="billing-info-value">{formatDate(billing.current_period_end)}</div>
              </div>
            )}
            <div className="billing-info-card">
              <div className="billing-info-icon"><CreditCard size={18} /></div>
              <div className="billing-info-label">Payment Method</div>
              <div className="billing-info-value">
                {paymentMethodLabel(billing.collection_method)}
                {isActive && billing.collection_method === "charge_automatically" && !billing.cancel_at_period_end && !isMonthly && (
                  <button className="btn-link" style={{ marginLeft: 8, fontSize: 13 }} onClick={() => setShowSwitchToInvoice(true)}>
                    Switch to invoice
                  </button>
                )}
              </div>
            </div>
            {(billing.extra_sites?.length ?? 0) > 0 && (
              <div className="billing-info-card">
                <div className="billing-info-icon"><Building2 size={18} /></div>
                <div className="billing-info-label">Extra Sites</div>
                <div className="billing-info-value">
                  {billing.extra_sites!.join(", ")}
                  <div className="text-muted" style={{ fontSize: 13 }}>
                    {isMonthly ? `${usd(SITE_MONTHLY)}/month` : `${usd(SITE_YEARLY)}/year`} each
                  </div>
                </div>
              </div>
            )}
            {billing.billing_email && (
              <div className="billing-info-card">
                <div className="billing-info-icon"><Mail size={18} /></div>
                <div className="billing-info-label">Billing Email</div>
                <div className="billing-info-value">{billing.billing_email}</div>
              </div>
            )}
            {billing.subscribed_at && (
              <div className="billing-info-card">
                <div className="billing-info-icon"><Calendar size={18} /></div>
                <div className="billing-info-label">Customer Since</div>
                <div className="billing-info-value">{formatDate(billing.subscribed_at)}</div>
              </div>
            )}
          </div>

          {/* What's included */}
          <div className="billing-plan-card">
            <div className="billing-section-title">What's included</div>
            <ul className="billing-plan-features">
              {features.map((f) => (
                <li key={f}>
                  <Check size={16} className="billing-plan-check" />
                  {f}
                </li>
              ))}
            </ul>
          </div>

          {/* Enterprise upgrade pitch */}
          {canUpgrade && (
            <div className="billing-plan-card upgrade-pitch">
              <div className="billing-plan-header">
                <div>
                  <div className="billing-plan-name">
                    <Sparkles size={18} />
                    Upgrade to Enterprise
                  </div>
                  <div className="billing-plan-price">
                    <span className="billing-plan-amount">{perMonth(ENTERPRISE_YEARLY)}</span>
                    <span className="billing-plan-period">/month</span>
                  </div>
                  <div className="billing-plan-billed">{usd(ENTERPRISE_YEARLY)} billed yearly &middot; Unlimited users</div>
                </div>
              </div>
              <ul className="billing-plan-features">
                {enterpriseFeatures.map((f) => (
                  <li key={f}>
                    <Check size={16} className="billing-plan-check" />
                    {f}
                  </li>
                ))}
              </ul>
              <div className="billing-plan-cta">
                <button className="btn-primary billing-plan-btn" onClick={() => setShowUpgradeModal(true)}>
                  Upgrade to Enterprise
                </button>
              </div>
            </div>
          )}
        </>)}
      </div>

      {showModal && (
        <Suspense fallback={null}>
          <PaymentChoiceModal onClose={() => setShowModal(false)} onSuccess={handleSubscribeSuccess} />
        </Suspense>
      )}

      {showUpgradeModal && (
        <Suspense fallback={null}>
          <EnterpriseUpgradeModal
            onClose={() => setShowUpgradeModal(false)}
            onSuccess={() => {
              queryClient.invalidateQueries({ queryKey: ["billing-status"] });
              refreshUser();
              setShowUpgradeModal(false);
              addToast("Upgrade to Enterprise complete! Your plan has been updated.", "success");
            }}
          />
        </Suspense>
      )}

      {showSwitchToAnnual && (
        <Suspense fallback={null}>
          <SwitchToAnnualModal
            onClose={() => setShowSwitchToAnnual(false)}
            onSuccess={() => {
              queryClient.invalidateQueries({ queryKey: ["billing-status"] });
              setShowSwitchToAnnual(false);
              addToast("Switched to yearly billing.", "success");
            }}
          />
        </Suspense>
      )}

      {showSwitchToInvoice && (
        <Suspense fallback={null}>
          <SwitchToInvoiceModal
            onClose={() => setShowSwitchToInvoice(false)}
            onSuccess={() => {
              queryClient.invalidateQueries({ queryKey: ["billing-status"] });
              refreshUser();
              setShowSwitchToInvoice(false);
              addToast("Switched to invoice billing. Future charges will be invoiced.", "success");
            }}
          />
        </Suspense>
      )}
    </div>
  );
}
