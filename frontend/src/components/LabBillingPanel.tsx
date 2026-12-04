/**
 * Super admin billing panel for one lab: live Stripe billing and the fixes
 * a billing support case needs (record a check, move a renewal, extend a
 * trial, undo or schedule a cancellation, restart a lapsed lab, credits and
 * refunds). Every action goes through Stripe on the server, so the lab's
 * status in LabAid always follows Stripe.
 */
import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { BillingSupportOverview, Lab } from "../api/types";
import { Modal } from "./Modal";
import { useToast } from "../context/ToastContext";
import { useSharedData } from "../context/SharedDataContext";
import { errorDetail } from "../utils/supplies";
import { ENTERPRISE_YEARLY, STANDARD_YEARLY, usd } from "../utils/pricing";

type Action = "mark-paid" | "renewal" | "trial" | "cancel" | "credit" | "refund" | "restart";

const PAID_METHODS = [
  { value: "check", label: "Check" },
  { value: "wire", label: "Wire or bank transfer" },
  { value: "other", label: "Other" },
];

/** A Stripe Unix timestamp as a short local date, or a dash when there is none. */
const date = (ts: number | null | undefined) =>
  ts ? new Date(ts * 1000).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" }) : "-";

/** Cents as dollars with two decimals, the way invoices show them. */
const money = (cents: number) =>
  `$${(cents / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

/** "YYYY-MM-DD" for a date input, in local time. */
const inputDate = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

/** End of the chosen day in local time, so "renews on the 18th" doesn't land on the 17th elsewhere. */
const endOfDay = (value: string) => new Date(`${value}T23:59:00`).toISOString();

/** Dollars typed in a form, as whole cents for Stripe. */
const toCents = (value: string) => Math.round(parseFloat(value || "0") * 100);

const INVOICE_STATUS: Record<string, string> = {
  draft: "badge-muted", open: "badge-warning", paid: "badge-success", void: "badge-muted", uncollectible: "badge-danger",
};

/** The billing panel dialog for one lab; ``onClose`` closes it. */
export default function LabBillingPanel({ lab, onClose }: { lab: Lab; onClose: () => void }) {
  const queryClient = useQueryClient();
  const { refreshLabs } = useSharedData();
  const { addToast } = useToast();
  const queryKey = ["lab-billing-support", lab.id];
  const { data, isLoading, error } = useQuery<BillingSupportOverview>({
    queryKey,
    queryFn: () => api.get(`/labs/${lab.id}/billing-support`).then((r) => r.data),
  });

  const [action, setAction] = useState<Action | null>(null);
  const [target, setTarget] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [method, setMethod] = useState("check");
  const [reference, setReference] = useState("");
  const [day, setDay] = useState("");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [atPeriodEnd, setAtPeriodEnd] = useState(true);
  const [tier, setTier] = useState<"standard" | "enterprise">("standard");
  const [alreadyPaid, setAlreadyPaid] = useState(false);
  // Made once per opened form: the server keys Stripe's idempotency on it, so
  // a resent credit or refund happens once but a second deliberate one is new.
  const [requestId, setRequestId] = useState("");

  const open = (next: Action, id: string | null = null, preset = "") => {
    setAction(next);
    setTarget(id);
    setFormError(null);
    setReference("");
    setNote("");
    setAmount(next === "refund" ? preset : "");
    setDay(next === "renewal" || next === "trial" ? preset : "");
    setMethod("check");
    setAtPeriodEnd(true);
    setAlreadyPaid(false);
    setRequestId(crypto.randomUUID());
  };

  const run = async (request: () => Promise<{ data: unknown }>, done: string) => {
    setBusy(true);
    setFormError(null);
    try {
      const res = await request();
      if (res.data && typeof res.data === "object" && "invoices" in res.data) {
        queryClient.setQueryData(queryKey, res.data);
      } else {
        await queryClient.invalidateQueries({ queryKey });
      }
      await queryClient.invalidateQueries({ queryKey: ["labs"] });
      refreshLabs();
      addToast(done, "success");
      setAction(null);
    } catch (err) {
      setFormError(errorDetail(err, "Stripe didn't accept the change"));
    } finally {
      setBusy(false);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const base = `/labs/${lab.id}/billing-support`;
    switch (action) {
      case "mark-paid":
        return run(() => api.post(`${base}/mark-paid`, { invoice_id: target, method, reference }), "Invoice marked paid");
      case "renewal":
        return run(() => api.post(`${base}/move-renewal`, { renews_at: endOfDay(day) }), "Renewal date moved");
      case "trial":
        return run(() => api.patch(`/labs/${lab.id}/trial`, { trial_ends_at: endOfDay(day) }), "Trial extended");
      case "cancel":
        return run(() => api.post(`${base}/cancel`, { at_period_end: atPeriodEnd, note }),
          atPeriodEnd ? "Cancellation scheduled" : "Subscription cancelled");
      case "credit":
        return run(() => api.post(`${base}/credit`, { amount_cents: toCents(amount), note, request_id: requestId }), "Credit added");
      case "refund":
        return run(() => api.post(`${base}/refund`, { charge_id: target, amount_cents: toCents(amount), note, request_id: requestId }), "Refund issued");
      case "restart":
        return run(() => api.post(`/labs/${lab.id}/admin-subscribe`, {
          plan_tier: tier,
          ...(alreadyPaid ? { paid_method: method, paid_reference: reference } : {}),
        }), alreadyPaid ? "Subscription restarted and marked paid" : "Subscription restarted, invoice sent");
    }
  };

  const resume = () => run(() => api.post(`/labs/${lab.id}/billing-support/resume`), "Cancellation undone");

  const sub = data?.subscription;
  const cancelled = lab.billing_status === "cancelled";
  const onTrial = lab.billing_status === "trial";
  const paidActive = lab.billing_status === "active" && sub && !sub.cancel_at_period_end;
  const running = sub && !cancelled;
  const today = new Date();
  const renewalMin = sub?.current_period_end ? inputDate(new Date(sub.current_period_end * 1000 + 86400000)) : undefined;
  const trialMax = inputDate(new Date(today.getTime() + 90 * 86400000));

  const form = action && (
    <form className="billing-panel-form" onSubmit={submit}>
      {action === "mark-paid" && (
        <>
          <h3>Record a payment made outside Stripe</h3>
          <p className="page-desc">Stripe marks the invoice paid and the lab becomes Active. The renewal date doesn't change.</p>
          <PaidFields method={method} setMethod={setMethod} reference={reference} setReference={setReference} />
        </>
      )}
      {action === "renewal" && (
        <>
          <h3>Move the next renewal later</h3>
          <p className="page-desc">
            The lab gets free days until the new date and is billed the full price then, by card or invoice as now.
            Later renewals follow the new date. Stripe can only move a renewal later, not earlier.
            It now renews on {date(sub?.current_period_end)}.
          </p>
          <div className="form-group">
            <label htmlFor="bp-renewal">New renewal date</label>
            <input id="bp-renewal" type="date" required min={renewalMin} value={day} onChange={(e) => setDay(e.target.value)} />
          </div>
        </>
      )}
      {action === "trial" && (
        <>
          <h3>Extend the free trial</h3>
          <p className="page-desc">Stripe moves the trial end. If the lab hasn't chosen a plan by then, the trial ends as usual.</p>
          <div className="form-group">
            <label htmlFor="bp-trial">Trial ends</label>
            <input id="bp-trial" type="date" required min={inputDate(today)} max={trialMax} value={day} onChange={(e) => setDay(e.target.value)} />
          </div>
        </>
      )}
      {action === "cancel" && (
        <>
          <h3>Cancel the subscription</h3>
          <div className="billing-panel-choice">
            <label><input type="radio" checked={atPeriodEnd} onChange={() => setAtPeriodEnd(true)} /> At the end of the paid period ({date(sub?.current_period_end)})</label>
            <label><input type="radio" checked={!atPeriodEnd} onChange={() => setAtPeriodEnd(false)} /> Now. The lab becomes read-only at once.</label>
          </div>
          <p className="page-desc">Nothing is refunded automatically. A cancellation at period end can be undone until then.</p>
          <NoteField note={note} setNote={setNote} label="Reason (kept in Stripe and the audit log)" />
        </>
      )}
      {action === "credit" && (
        <>
          <h3>Add account credit</h3>
          <p className="page-desc">Stripe takes the credit off the lab's next invoices. Access and renewal dates don't change.</p>
          <AmountField amount={amount} setAmount={setAmount} />
          <NoteField note={note} setNote={setNote} label="Reason (shown on the customer's balance)" />
        </>
      )}
      {action === "refund" && (
        <>
          <h3>Refund a payment</h3>
          <p className="page-desc">The money goes back to the card or bank account. Access and the renewal date don't change; cancel separately if the lab is leaving.</p>
          <AmountField amount={amount} setAmount={setAmount} />
          <NoteField note={note} setNote={setNote} label="Reason (kept in Stripe and the audit log)" />
        </>
      )}
      {action === "restart" && (
        <>
          <h3>Restart billing</h3>
          <p className="page-desc">
            Stripe can't reopen a cancelled subscription, so this starts a new yearly one today. The next renewal is a year from today.
          </p>
          <div className="plan-selector">
            {(["standard", "enterprise"] as const).map((t) => (
              <button key={t} type="button" className={`plan-option${tier === t ? " plan-option--selected" : ""}`} onClick={() => setTier(t)}>
                <strong>{t === "enterprise" ? "Enterprise" : "Standard"}</strong>
                <div className="text-muted">{usd(t === "enterprise" ? ENTERPRISE_YEARLY : STANDARD_YEARLY)}/year</div>
              </button>
            ))}
          </div>
          <div className="billing-panel-choice">
            <label><input type="radio" checked={!alreadyPaid} onChange={() => setAlreadyPaid(false)} /> Email an invoice (30 days to pay; the lab can work meanwhile)</label>
            <label><input type="radio" checked={alreadyPaid} onChange={() => setAlreadyPaid(true)} /> They already paid by check or transfer</label>
          </div>
          {alreadyPaid && <PaidFields method={method} setMethod={setMethod} reference={reference} setReference={setReference} />}
        </>
      )}
      {formError && <div className="form-error">{formError}</div>}
      <div className="action-btns">
        <button type="submit" className={action === "cancel" || action === "refund" ? "btn-danger" : "btn-primary"} disabled={busy}>
          {busy ? "Saving..." : "Confirm"}
        </button>
        <button type="button" className="btn-secondary" onClick={() => setAction(null)} disabled={busy}>Back</button>
      </div>
    </form>
  );

  return (
    <Modal onClose={onClose} ariaLabel={`Billing for ${lab.name}`}>
      <div className="modal-content billing-panel">
        <h2>Billing</h2>
        <p className="billing-panel-lab">{lab.name}</p>
        {isLoading && <p className="text-muted">Loading from Stripe...</p>}
        {error && <div className="form-error">{errorDetail(error, "Could not load billing from Stripe")}</div>}
        {data && (form || (
          <>
            <dl className="billing-panel-summary">
              <div><dt>Status</dt><dd>{statusLabel(lab, sub?.free_days)}</dd></div>
              {sub && <div><dt>Plan</dt><dd>{sub.plan_tier === "enterprise" ? "Enterprise" : "Standard"}, billed {sub.billing_interval === "month" ? "monthly" : "yearly"}</dd></div>}
              {sub && <div><dt>Pays by</dt><dd>{sub.collection_method === "send_invoice" ? "Invoice" : "Card"}</dd></div>}
              {sub && !cancelled && (
                <div>
                  <dt>{onTrial ? "Trial ends" : sub.cancel_at_period_end ? "Ends" : "Renews"}</dt>
                  <dd>{date(onTrial ? sub.trial_end : sub.current_period_end)}{sub.free_days && " (free days until then)"}</dd>
                </div>
              )}
              <div><dt>Account credit</dt><dd>{money(data.credit_cents)}</dd></div>
            </dl>

            <div className="billing-panel-actions">
              {onTrial && running && <button className="btn-sm btn-secondary" onClick={() => open("trial", null, sub?.trial_end ? inputDate(new Date(sub.trial_end * 1000)) : "")}>Extend trial</button>}
              {paidActive && <button className="btn-sm btn-secondary" onClick={() => open("renewal", null, renewalMin)}>Move renewal date</button>}
              {sub?.cancel_at_period_end && !cancelled && <button className="btn-sm btn-primary" onClick={resume} disabled={busy}>Undo cancellation</button>}
              {cancelled && <button className="btn-sm btn-primary" onClick={() => open("restart")}>Restart billing</button>}
              <button className="btn-sm btn-secondary" onClick={() => open("credit")}>Add credit</button>
              {running && !sub?.cancel_at_period_end && <button className="btn-sm btn-danger-outline" onClick={() => open("cancel")}>Cancel subscription</button>}
            </div>
            {formError && <div className="form-error">{formError}</div>}

            <h3>Invoices</h3>
            {data.invoices.length === 0 ? <p className="text-muted">No invoices yet.</p> : (
              <div className="table-scroll mobile-cards">
                <table>
                  <thead><tr><th>Invoice</th><th>Date</th><th>Amount</th><th>Status</th><th /></tr></thead>
                  <tbody>
                    {data.invoices.map((inv) => (
                      <tr key={inv.id}>
                        <td data-label="Invoice">
                          {inv.hosted_invoice_url ? <a href={inv.hosted_invoice_url} target="_blank" rel="noreferrer">{inv.number || "Draft"}</a> : inv.number || "Draft"}
                        </td>
                        <td data-label="Date">{date(inv.created)}</td>
                        <td data-label="Amount">{money(inv.total)}</td>
                        <td data-label="Status">
                          <span className={`badge ${INVOICE_STATUS[inv.status ?? ""] ?? "badge-muted"}`}>{inv.status}</span>
                          {inv.status === "open" && inv.due_date && <span className="text-muted"> due {date(inv.due_date)}</span>}
                        </td>
                        <td data-label="">
                          {inv.status === "open" && <button className="btn-sm btn-secondary" onClick={() => open("mark-paid", inv.id)}>Mark paid</button>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <h3>Payments</h3>
            {data.payments.length === 0 ? <p className="text-muted">No card or bank payments. Checks and transfers show on the invoice only.</p> : (
              <div className="table-scroll mobile-cards">
                <table>
                  <thead><tr><th>Date</th><th>Amount</th><th>Refunded</th><th /></tr></thead>
                  <tbody>
                    {data.payments.map((p) => {
                      const refundable = p.status === "succeeded" ? p.amount - p.amount_refunded : 0;
                      return (
                        <tr key={p.id}>
                          <td data-label="Date">{date(p.created)}</td>
                          <td data-label="Amount">{money(p.amount)}{p.status !== "succeeded" && <span className="text-muted"> ({p.status})</span>}</td>
                          <td data-label="Refunded">{p.amount_refunded ? money(p.amount_refunded) : "-"}</td>
                          <td data-label="">
                            {refundable > 0 && <button className="btn-sm btn-secondary" onClick={() => open("refund", p.id, (refundable / 100).toFixed(2))}>Refund</button>}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            <div className="billing-panel-footer">
              <a href={data.customer_dashboard_url} target="_blank" rel="noreferrer">Open in Stripe</a>
              <button className="btn-secondary" onClick={onClose}>Close</button>
            </div>
          </>
        ))}
      </div>
    </Modal>
  );
}

/** Plain-words billing status for the summary, which says when a paid lab is in free days. */
function statusLabel(lab: Lab, freeDays: boolean | undefined) {
  if (lab.suspended_by_admin) return "Suspended by you (read-only)";
  switch (lab.billing_status) {
    case "active": return freeDays ? "Active, in free days" : "Active";
    case "invoice_pending": return "Active, invoice not yet paid";
    case "past_due": return "Past due (Stripe is retrying)";
    case "trial": return "Free trial";
    case "cancelled": return "Cancelled (read-only)";
    default: return lab.billing_status;
  }
}

/** How an out-of-band payment arrived and its check or transfer reference. */
function PaidFields({ method, setMethod, reference, setReference }: {
  method: string; setMethod: (v: string) => void; reference: string; setReference: (v: string) => void;
}) {
  return (
    <div className="form-row">
      <div className="form-group">
        <label htmlFor="bp-method">Paid by</label>
        <select id="bp-method" value={method} onChange={(e) => setMethod(e.target.value)}>
          {PAID_METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
      </div>
      <div className="form-group">
        <label htmlFor="bp-reference">Check number or reference</label>
        <input id="bp-reference" required maxLength={100} value={reference} onChange={(e) => setReference(e.target.value)} />
      </div>
    </div>
  );
}

/** Dollar amount input for credits and refunds. */
function AmountField({ amount, setAmount }: { amount: string; setAmount: (v: string) => void }) {
  return (
    <div className="form-group">
      <label htmlFor="bp-amount">Amount (USD)</label>
      <input id="bp-amount" type="number" inputMode="decimal" required min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} />
    </div>
  );
}

/** Required reason, kept in Stripe and in the audit log. */
function NoteField({ note, setNote, label }: { note: string; setNote: (v: string) => void; label: string }) {
  return (
    <div className="form-group">
      <label htmlFor="bp-note">{label}</label>
      <input id="bp-note" required maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} />
    </div>
  );
}
