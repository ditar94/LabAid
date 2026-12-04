/**
 * Super admin revenue reporting, read from Stripe through /admin/billing-metrics.
 *
 * `RevenueOverview` is the full section at the top of Analytics; `RevenueHeadline`
 * is the compact strip on the super admin dashboard. Both share one cached query.
 * `LeadSources` summarizes the demo funnel rows, so it follows the page's date range.
 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ExternalLink, RefreshCw } from "lucide-react";
import api from "../api/client";

interface TrialCohort {
  month: string;
  started: number;
  converted: number;
  in_trial: number;
  expired: number;
  still_paying: number;
  conversion_rate: number | null;
}

interface TrendPoint {
  month: string;
  mrr_cents: number;
  paying_labs: number;
  new_mrr_cents: number;
  churned_mrr_cents: number;
  new_labs: number;
  churned_labs: number;
}

interface Renewal {
  lab_id: string;
  lab_name: string;
  renews_at: string;
  amount_cents: number;
  interval: string | null;
  plan_tier: string;
  payment_method: "card" | "invoice";
  status: string;
  will_cancel: boolean;
}

interface RiskBucket {
  labs: number;
  mrr_cents: number;
}

export interface BillingMetrics {
  stripe_available: boolean;
  generated_at: string | null;
  mrr_cents: number;
  arr_cents: number;
  paying_labs: number;
  arpa_cents: number;
  plans: { plan_tier: string; interval: string; labs: number; mrr_cents: number }[];
  trend: TrendPoint[];
  churn: {
    window_days: number;
    labs_at_start: number;
    churned_labs: number;
    churned_mrr_cents: number;
    new_labs: number;
    new_mrr_cents: number;
    logo_churn_rate: number | null;
    revenue_churn_rate: number | null;
  } | null;
  cancellation_reasons: { reason: string; labs: number }[];
  at_risk: { past_due: RiskBucket; cancelling: RiskBucket } | null;
  trials: {
    active: number;
    ending_7d: number;
    converted: number;
    expired: number;
    conversion_rate: number | null;
    cohorts: TrialCohort[];
  } | null;
  renewals: Renewal[];
}

/** One demo lead as the conversion funnel returns it; only the fields used here. */
export interface LeadSourceRow {
  demo_source: string | null;
  lab_name: string | null;
  billing_status: string | null;
}

const STRIPE_BILLING_URL = "https://dashboard.stripe.com/billing";

// Stripe's cancellation feedback codes, plus LabAid's fallbacks, in plain words.
const REASON_LABELS: Record<string, string> = {
  too_expensive: "Too expensive",
  missing_features: "Missing features",
  switched_service: "Switched to another product",
  unused: "Not using it enough",
  customer_service: "Customer service",
  too_complex: "Too complicated",
  low_quality: "Quality issues",
  other: "Other",
  payment_failed: "Payment failed",
  payment_disputed: "Payment disputed",
  no_reason_given: "No reason given",
};

/**
 * Revenue, trial and renewal figures from the server, which reads them from Stripe. Kept for
 * five minutes, matching the server's own cache, so switching tabs doesn't call Stripe again.
 */
function useBillingMetrics(enabled: boolean) {
  return useQuery<BillingMetrics>({
    queryKey: ["billing-metrics"],
    queryFn: () => api.get("/admin/billing-metrics").then((r) => r.data),
    enabled,
    staleTime: 5 * 60 * 1000,
  });
}

/**
 * Format cents as dollars. Whole amounts drop the cents; with `compact` large amounts
 * shorten ("$12.5K") so tiles stay readable on a phone.
 */
function money(cents: number, compact = false): string {
  const dollars = cents / 100;
  if (compact && Math.abs(dollars) >= 10000) {
    return new Intl.NumberFormat(undefined, {
      style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1,
    }).format(dollars);
  }
  return new Intl.NumberFormat(undefined, {
    style: "currency", currency: "USD", maximumFractionDigits: dollars % 1 === 0 ? 0 : 2,
  }).format(dollars);
}

/**
 * Format a percentage, with one decimal below 10% where the difference matters; a dash when
 * there's no data yet.
 */
function pct(value: number | null | undefined): string {
  return value == null ? "–" : `${value.toFixed(value > 0 && value < 10 ? 1 : 0)}%`;
}

/**
 * Name a YYYY-MM month in the viewer's locale: "Nov" on chart axes, "Nov 2026" or "November
 * 2026" in text.
 */
function monthLabel(key: string, style: "short" | "medium" | "long" = "short"): string {
  const [y, m] = key.split("-").map(Number);
  const options: Intl.DateTimeFormatOptions = style === "short"
    ? { month: "short" }
    : { month: style === "long" ? "long" : "short", year: "numeric" };
  return new Date(y, m - 1, 1).toLocaleDateString(undefined, options);
}

/** Plan name with its billing cycle, such as "Standard · Annual". */
function planLabel(tier: string, interval: string | null): string {
  const name = tier === "enterprise" ? "Enterprise" : "Standard";
  if (interval === "month") return `${name} · Monthly`;
  if (interval === "year") return `${name} · Annual`;
  return name;
}

/**
 * Change against last month in green or red. `invert` flips the colors for a figure where a
 * drop is good.
 */
function Delta({ value, invert = false }: { value: number; invert?: boolean }) {
  if (value === 0) return <span className="saas-delta">no change</span>;
  const good = invert ? value < 0 : value > 0;
  return (
    <span className={`saas-delta ${good ? "up" : "down"}`}>
      {value > 0 ? "+" : "−"}{money(Math.abs(value), true)}
    </span>
  );
}

/** Monthly MRR bars with a hover readout; the latest month is emphasized. */
function MrrTrendChart({ trend }: { trend: TrendPoint[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const max = Math.max(1, ...trend.map((p) => p.mrr_cents));
  const active = hover ?? trend.length - 1;
  const point = trend[active];
  if (!point) return null;

  return (
    <div className="saas-chart">
      <div className="saas-chart-readout" aria-live="polite">
        <span className="saas-chart-readout-month">{monthLabel(point.month, "long")}</span>
        <span className="saas-chart-readout-value">{money(point.mrr_cents)} MRR</span>
        <span className="text-muted">
          {point.paying_labs} paying lab{point.paying_labs === 1 ? "" : "s"}
          {point.new_labs > 0 && <> · <span className="saas-text-good">+{point.new_labs} new ({money(point.new_mrr_cents, true)})</span></>}
          {point.churned_labs > 0 && <> · <span className="saas-text-bad">−{point.churned_labs} lost ({money(point.churned_mrr_cents, true)})</span></>}
        </span>
      </div>
      <div className="saas-chart-plot" role="img" aria-label="Monthly recurring revenue, last 12 months" onMouseLeave={() => setHover(null)}>
        {trend.map((p, i) => (
          <button
            type="button"
            key={p.month}
            className={`saas-chart-col${i === active ? " active" : ""}`}
            onMouseEnter={() => setHover(i)}
            onFocus={() => setHover(i)}
            onBlur={() => setHover(null)}
            aria-label={`${monthLabel(p.month, "long")}: ${money(p.mrr_cents)}`}
          >
            <span className="saas-chart-bar-track">
              <span
                className="saas-chart-bar"
                style={{ height: p.mrr_cents > 0 ? `max(4px, ${(p.mrr_cents / max) * 100}%)` : 0 }}
              />
            </span>
            <span className="saas-chart-label">{monthLabel(p.month)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** When the figures were read from Stripe, with a refresh button and a link to Stripe's own billing pages. */
function UpdatedLine({ metrics, onRefresh, refreshing }: { metrics: BillingMetrics; onRefresh: () => void; refreshing: boolean }) {
  const when = metrics.generated_at
    ? new Date(metrics.generated_at).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })
    : null;
  return (
    <div className="saas-updated">
      {when && <span className="text-muted">From Stripe, updated {when}</span>}
      <button type="button" className="btn-secondary btn-sm" onClick={onRefresh} disabled={refreshing}>
        <RefreshCw size={14} className={refreshing ? "saas-spin" : undefined} /> Refresh
      </button>
      <a className="saas-link-btn" href={STRIPE_BILLING_URL} target="_blank" rel="noopener noreferrer">
        Stripe <ExternalLink size={14} />
      </a>
    </div>
  );
}

/** Demos, trials and paid labs per lead source, from the conversion funnel rows. */
export function LeadSources({ rows }: { rows: LeadSourceRow[] }) {
  const sources = useMemo(() => {
    const bySource = new Map<string, { source: string; demos: number; trials: number; paid: number }>();
    for (const row of rows) {
      const source = row.demo_source || "Direct / unknown";
      const entry = bySource.get(source) ?? { source, demos: 0, trials: 0, paid: 0 };
      entry.demos += 1;
      if (row.lab_name) entry.trials += 1;
      if (row.billing_status === "active") entry.paid += 1;
      bySource.set(source, entry);
    }
    return [...bySource.values()].sort((a, b) => b.demos - a.demos);
  }, [rows]);

  return (
    <div className="card saas-card">
      <h2 className="saas-card-title">Lead sources</h2>
      {sources.length === 0 ? (
        <p className="text-muted">No demo leads in this period.</p>
      ) : (
        <div className="table-scroll saas-table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Source</th>
                <th className="saas-num">Demos</th>
                <th className="saas-num">Trials</th>
                <th className="saas-num">Paid</th>
                <th className="saas-num">Demo → paid</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((s) => (
                <tr key={s.source}>
                  <td data-label="Source">{s.source}</td>
                  <td data-label="Demos" className="saas-num">{s.demos}</td>
                  <td data-label="Trials" className="saas-num">{s.trials}</td>
                  <td data-label="Paid" className="saas-num">{s.paid}</td>
                  <td data-label="Demo → paid" className="saas-num">{pct(s.demos ? (s.paid / s.demos) * 100 : null)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

const RENEWAL_WINDOWS = [30, 60, 90] as const;

/** Renewals within the chosen window, counted from when Stripe was last read. */
function Renewals({ renewals, asOf }: { renewals: Renewal[]; asOf: string | null }) {
  const [days, setDays] = useState<(typeof RENEWAL_WINDOWS)[number]>(30);
  const shown = useMemo(() => {
    if (!asOf) return renewals;
    const cutoff = new Date(asOf).getTime() + days * 86400000;
    return renewals.filter((r) => new Date(r.renews_at).getTime() <= cutoff);
  }, [renewals, days, asOf]);
  const total = shown.filter((r) => !r.will_cancel).reduce((sum, r) => sum + r.amount_cents, 0);

  return (
    <div className="card saas-card">
      <div className="saas-card-head">
        <div>
          <h2 className="saas-card-title">Upcoming renewals</h2>
          <p className="saas-card-sub">
            {shown.length} renewal{shown.length === 1 ? "" : "s"} · {money(total)} expected in the next {days} days
          </p>
        </div>
        <div className="view-toggle saas-window-toggle" role="group" aria-label="Renewal window">
          {RENEWAL_WINDOWS.map((d) => (
            <button
              key={d}
              type="button"
              className={`view-toggle-btn${days === d ? " active" : ""}`}
              onClick={() => setDays(d)}
            >
              {d} days
            </button>
          ))}
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="text-muted">No renewals in the next {days} days.</p>
      ) : (
        <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Lab</th>
                <th>Renews</th>
                <th className="saas-num">Amount</th>
                <th>Plan</th>
                <th>Pays by</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={`${r.lab_id}-${r.renews_at}`}>
                  <td data-label="Lab" className="saas-lab-name">{r.lab_name}</td>
                  <td data-label="Renews">{new Date(r.renews_at).toLocaleDateString()}</td>
                  <td data-label="Amount" className="saas-num">{money(r.amount_cents)}</td>
                  <td data-label="Plan">{planLabel(r.plan_tier, r.interval)}</td>
                  <td data-label="Pays by">{r.payment_method === "invoice" ? "Invoice" : "Card"}</td>
                  <td data-label="Status">
                    {r.will_cancel ? (
                      <span className="badge badge-danger">Ends, won't renew</span>
                    ) : r.status === "past_due" ? (
                      <span className="badge badge-warning">Past due</span>
                    ) : (
                      <span className="badge badge-success">Renews</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * Trials grouped by the month they started, with how many converted, lapsed or are still
 * running. Conversion counts only finished trials, so a young month isn't shown as failing.
 */
function TrialCohorts({ trials }: { trials: NonNullable<BillingMetrics["trials"]> }) {
  return (
    <div className="card saas-card">
      <div className="saas-card-head">
        <div>
          <h2 className="saas-card-title">Trials by start month</h2>
          <p className="saas-card-sub">
            Every signup, from a demo or direct. Conversion counts finished trials only.
          </p>
        </div>
      </div>
      {trials.cohorts.length === 0 ? (
        <p className="text-muted">No trials in the last 12 months.</p>
      ) : (
        <div className="table-scroll saas-table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Started</th>
                <th className="saas-num">Trials</th>
                <th className="saas-num">Converted</th>
                <th className="saas-num">In trial</th>
                <th className="saas-num">Expired</th>
                <th className="saas-num">Conversion</th>
                <th className="saas-num">Still paying</th>
              </tr>
            </thead>
            <tbody>
              {trials.cohorts.map((c) => (
                <tr key={c.month}>
                  <td data-label="Started" className="saas-nowrap">{monthLabel(c.month, "medium")}</td>
                  <td data-label="Trials" className="saas-num">{c.started}</td>
                  <td data-label="Converted" className="saas-num">{c.converted}</td>
                  <td data-label="In trial" className="saas-num">{c.in_trial}</td>
                  <td data-label="Expired" className="saas-num">{c.expired}</td>
                  <td data-label="Conversion" className="saas-num"><strong>{pct(c.conversion_rate)}</strong></td>
                  <td data-label="Still paying" className="saas-num">{c.still_paying}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/**
 * Shown in place of the revenue cards when Stripe can't be reached, so the page says why
 * instead of showing zeros.
 */
function StripeUnavailable() {
  return (
    <div className="card saas-card saas-unavailable">
      <h2 className="saas-card-title">Revenue</h2>
      <p className="text-muted">
        Stripe couldn't be reached, so revenue figures aren't available right now. Try again in a minute.
      </p>
    </div>
  );
}

/** Full revenue section for the Analytics page. */
export function RevenueOverview() {
  const queryClient = useQueryClient();
  const { data: m, isLoading } = useBillingMetrics(true);
  const [refreshing, setRefreshing] = useState(false);

  const refresh = async () => {
    setRefreshing(true);
    try {
      const fresh = await api.get("/admin/billing-metrics", { params: { refresh: true } }).then((r) => r.data);
      queryClient.setQueryData(["billing-metrics"], fresh);
    } finally {
      setRefreshing(false);
    }
  };

  if (isLoading) return <div className="skeleton" style={{ height: 320, marginBottom: 24 }} />;
  if (!m || !m.stripe_available) {
    return <StripeUnavailable />;
  }

  const thisMonth = m.trend[m.trend.length - 1];
  const lastMonth = m.trend[m.trend.length - 2];
  const mrrChange = thisMonth && lastMonth ? thisMonth.mrr_cents - lastMonth.mrr_cents : 0;
  const churn = m.churn;
  const trials = m.trials;
  const risk = m.at_risk;
  const reasonTotal = m.cancellation_reasons.reduce((sum, r) => sum + r.labs, 0);

  return (
    <section className="saas-section" aria-labelledby="saas-revenue-title">
      <div className="saas-section-head">
        <h2 id="saas-revenue-title" className="saas-section-title">Revenue</h2>
        <UpdatedLine metrics={m} onRefresh={refresh} refreshing={refreshing} />
      </div>

      <div className="saas-kpis">
        <div className="saas-kpi saas-kpi-hero">
          <div className="saas-kpi-label" title="Monthly recurring revenue">MRR</div>
          <div className="saas-kpi-value">{money(m.mrr_cents)}</div>
          <div className="saas-kpi-foot"><Delta value={mrrChange} /> since last month</div>
        </div>
        <div className="saas-kpi">
          <div className="saas-kpi-label">Annual run rate</div>
          <div className="saas-kpi-value">{money(m.arr_cents, true)}</div>
          <div className="saas-kpi-foot">MRR × 12</div>
        </div>
        <div className="saas-kpi">
          <div className="saas-kpi-label">Paying labs</div>
          <div className="saas-kpi-value">{m.paying_labs}</div>
          <div className="saas-kpi-foot">{money(Math.round(m.arpa_cents / 100) * 100)} average per lab / mo</div>
        </div>
        <div className="saas-kpi">
          <div className="saas-kpi-label">Trial conversion</div>
          <div className="saas-kpi-value">{pct(trials?.conversion_rate)}</div>
          <div className="saas-kpi-foot">
            {trials ? `${trials.converted} of ${trials.converted + trials.expired} finished trials` : "–"}
          </div>
        </div>
        <div className="saas-kpi">
          <div className="saas-kpi-label">Churn, last {churn?.window_days ?? 30} days</div>
          <div className="saas-kpi-value">{pct(churn?.logo_churn_rate)}</div>
          <div className="saas-kpi-foot">
            {churn ? `${churn.churned_labs} lab${churn.churned_labs === 1 ? "" : "s"} · ${money(churn.churned_mrr_cents)} MRR lost` : "–"}
          </div>
        </div>
      </div>

      <div className="saas-grid">
        <div className="card saas-card saas-span-2">
          <div className="saas-card-head">
            <h2 className="saas-card-title">MRR, last 12 months</h2>
          </div>
          <MrrTrendChart trend={m.trend} />
        </div>

        <div className="card saas-card">
          <h2 className="saas-card-title">Last {churn?.window_days ?? 30} days</h2>
          <dl className="saas-list">
            <div><dt>New revenue</dt><dd className="saas-text-good">+{money(churn?.new_mrr_cents ?? 0)}</dd></div>
            <div><dt>New paying labs</dt><dd>{churn?.new_labs ?? 0}</dd></div>
            <div><dt>Lost revenue</dt><dd className={churn?.churned_mrr_cents ? "saas-text-bad" : undefined}>−{money(churn?.churned_mrr_cents ?? 0)}</dd></div>
            <div><dt>Labs lost</dt><dd>{churn?.churned_labs ?? 0}</dd></div>
            <div><dt>Revenue churn</dt><dd>{pct(churn?.revenue_churn_rate)}</dd></div>
          </dl>
          <h3 className="saas-card-subtitle">Revenue at risk</h3>
          <dl className="saas-list">
            <div>
              <dt>Past due ({risk?.past_due.labs ?? 0})</dt>
              <dd className={risk?.past_due.labs ? "saas-text-warn" : undefined}>{money(risk?.past_due.mrr_cents ?? 0)}/mo</dd>
            </div>
            <div>
              <dt>Cancelling at renewal ({risk?.cancelling.labs ?? 0})</dt>
              <dd className={risk?.cancelling.labs ? "saas-text-bad" : undefined}>{money(risk?.cancelling.mrr_cents ?? 0)}/mo</dd>
            </div>
          </dl>
        </div>
      </div>

      <Renewals renewals={m.renewals} asOf={m.generated_at} />

      {trials && <TrialCohorts trials={trials} />}

      <div className="saas-grid saas-grid-2">
        <div className="card saas-card">
          <h2 className="saas-card-title">Plan mix</h2>
          {m.plans.length === 0 ? (
            <p className="text-muted">No paying labs yet.</p>
          ) : (
            <ul className="saas-share-list">
              {m.plans.map((p) => (
                <li key={`${p.plan_tier}-${p.interval}`}>
                  <div className="saas-share-row">
                    <span>{planLabel(p.plan_tier, p.interval)}</span>
                    <span className="text-muted">{p.labs} lab{p.labs === 1 ? "" : "s"} · {money(p.mrr_cents)}/mo</span>
                  </div>
                  <span className="saas-share-track">
                    <span className="saas-share-fill" style={{ width: `${m.mrr_cents ? (p.mrr_cents / m.mrr_cents) * 100 : 0}%` }} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="card saas-card">
          <h2 className="saas-card-title">Why labs cancelled</h2>
          <p className="saas-card-sub">Paying labs lost in the last 12 months</p>
          {m.cancellation_reasons.length === 0 ? (
            <p className="text-muted">No paying lab has cancelled.</p>
          ) : (
            <ul className="saas-share-list">
              {m.cancellation_reasons.map((r) => (
                <li key={r.reason}>
                  <div className="saas-share-row">
                    <span>{REASON_LABELS[r.reason] ?? r.reason}</span>
                    <span className="text-muted">{r.labs}</span>
                  </div>
                  <span className="saas-share-track">
                    <span className="saas-share-fill muted" style={{ width: `${(r.labs / reasonTotal) * 100}%` }} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}

/** Compact revenue strip for the super admin dashboard, linking to Analytics. */
export function RevenueHeadline() {
  const { data: m } = useBillingMetrics(true);
  if (!m || !m.stripe_available) return null;
  return (
    <Link to="/analytics" className="saas-headline" aria-label="Revenue details in Analytics">
      <div><span className="saas-headline-value">{money(m.mrr_cents)}</span><span className="saas-headline-label">MRR</span></div>
      <div><span className="saas-headline-value">{money(m.arr_cents, true)}</span><span className="saas-headline-label">ARR</span></div>
      <div><span className="saas-headline-value">{m.paying_labs}</span><span className="saas-headline-label">Paying labs</span></div>
      <div><span className="saas-headline-value">{pct(m.trials?.conversion_rate)}</span><span className="saas-headline-label">Trial conversion</span></div>
      <div><span className="saas-headline-value">{pct(m.churn?.logo_churn_rate)}</span><span className="saas-headline-label">30-day churn</span></div>
      <span className="saas-headline-link">View revenue <ArrowRight size={14} /></span>
    </Link>
  );
}
