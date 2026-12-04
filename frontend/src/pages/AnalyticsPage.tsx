/**
 * Super admin Analytics page: the demo-to-customer funnel, sign-ups and conversions over time,
 * the lead list, and revenue figures from Stripe.
 */

import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Users, UserCheck, CreditCard, TrendingUp, Calendar, ArrowRight } from "lucide-react";
import api from "../api/client";
import { useAuth } from "../context/AuthContext";
import MonthPicker, { type DateRange } from "../components/MonthPicker";
import { FilterChips, ListSearch } from "../components/ListTools";
import { LeadSources, RevenueOverview } from "../components/RevenueOverview";

interface PeriodStats {
  period: string;
  demos: number;
  trials: number;
  paid: number;
}

interface FunnelRow {
  email: string;
  demo_date: string | null;
  demo_source: string | null;
  demo_logins: number;
  signup_date: string | null;
  lab_name: string | null;
  billing_status: string | null;
  paid_date: string | null;
}

interface ConversionFunnel {
  total_demos: number;
  converted_to_trial: number;
  converted_to_paid: number;
  demo_to_trial_rate: number;
  trial_to_paid_rate: number;
  monthly: PeriodStats[];
  weekly: PeriodStats[];
  rows: FunnelRow[];
}

/** A date in the viewer's locale, or a dash when there is none. */
function formatDate(d: string | null): string {
  if (!d) return "-";
  return new Date(d).toLocaleDateString();
}

/** Label a period key from the server: "Week 12, 2026" for weekly keys, "Mar 2026" for monthly ones. */
function formatPeriodLabel(period: string): string {
  if (period.includes("-W")) {
    const [year, week] = period.split("-W");
    return `Week ${parseInt(week)}, ${year}`;
  }
  const [year, month] = period.split("-");
  const date = new Date(parseInt(year), parseInt(month) - 1);
  return date.toLocaleDateString(undefined, { month: "short", year: "numeric" });
}

/** Badge for where a lead ended up: demo only, trial, paid, invoice pending, past due or cancelled. */
function statusBadge(status: string | null) {
  if (!status) return <span className="badge badge-info">Demo Only</span>;
  if (status === "active") return <span className="badge badge-success">Paid</span>;
  if (status === "trial") return <span className="badge badge-info">Trial</span>;
  if (status === "invoice_pending") return <span className="badge badge-warning">Invoice Pending</span>;
  if (status === "past_due") return <span className="badge badge-warning">Past Due</span>;
  if (status === "cancelled") return <span className="badge badge-danger">Cancelled</span>;
  return <span className="badge">{status}</span>;
}

/**
 * Whether a YYYY-MM period falls in the picked months; plain string comparison works because
 * the keys sort by date.
 */
function monthKeyInRange(period: string, fromKey: string, toKey: string): boolean {
  return period >= fromKey && period <= toKey;
}

/**
 * Whether a YYYY-Www period falls in the picked months, placing the week in its approximate
 * month (about 4.35 weeks each), which is close enough for a trend chart.
 */
function weekKeyInRange(period: string, fromKey: string, toKey: string): boolean {
  const [yearStr, weekPart] = period.split("-W");
  const year = parseInt(yearStr);
  const week = parseInt(weekPart);
  const approxMonth = Math.min(11, Math.floor((week - 1) / 4.345));
  const monthKey = `${year}-${String(approxMonth + 1).padStart(2, "0")}`;
  return monthKey >= fromKey && monthKey <= toKey;
}

/**
 * Table cell with the number and a bar sized against the column's largest value, so trends
 * read at a glance.
 */
function barCell(label: string, value: number, max: number, color: string) {
  const pct = max > 0 ? (value / max) * 100 : 0;
  return (
    <td data-label={label} style={{ textAlign: "right" }}>
      <span className="analytics-bar-cell">
        <span
          className="analytics-bar"
          style={{ width: `${pct}%`, backgroundColor: color }}
        />
        <span className="analytics-bar-value">{value}</span>
      </span>
    </td>
  );
}

const LEADS_PAGE_SIZE = 50;

// Lead stages in funnel order; "demo" is a lead that never started a lab.
const LEAD_STAGES = [
  { key: "demo", label: "Demo Only" },
  { key: "trial", label: "Trial" },
  { key: "active", label: "Paid" },
  { key: "invoice_pending", label: "Invoice Pending" },
  { key: "past_due", label: "Past Due" },
  { key: "cancelled", label: "Cancelled" },
];

/** The Analytics page. Super admin only. */
export default function AnalyticsPage() {
  const { user } = useAuth();
  const [periodView, setPeriodView] = useState<"monthly" | "weekly">("monthly");
  const [dateRange, setDateRange] = useState<DateRange | null>(null);
  const [leadsShown, setLeadsShown] = useState(LEADS_PAGE_SIZE);
  const [leadSearch, setLeadSearch] = useState("");
  const [leadStage, setLeadStage] = useState("all");

  const isSuperAdmin = user?.role === "super_admin";

  const { data: funnel, isLoading } = useQuery<ConversionFunnel>({
    queryKey: ["conversion-funnel"],
    queryFn: () => api.get("/admin/conversion-funnel").then((r) => r.data),
    enabled: isSuperAdmin,
  });

  useEffect(() => {
    setLeadsShown(LEADS_PAGE_SIZE);
  }, [dateRange, leadSearch, leadStage]);

  const filtered = useMemo(() => {
    if (!funnel) return null;
    if (!dateRange) return funnel;

    const fromKey = `${dateRange.fromYear}-${String(dateRange.fromMonth + 1).padStart(2, "0")}`;
    const toKey = `${dateRange.toYear}-${String(dateRange.toMonth + 1).padStart(2, "0")}`;

    const filteredMonthly = funnel.monthly.filter((p) => monthKeyInRange(p.period, fromKey, toKey));
    const filteredWeekly = funnel.weekly.filter((p) => weekKeyInRange(p.period, fromKey, toKey));

    const fromDate = new Date(dateRange.fromYear, dateRange.fromMonth, 1);
    const toDate = new Date(
      dateRange.toMonth === 11 ? dateRange.toYear + 1 : dateRange.toYear,
      dateRange.toMonth === 11 ? 0 : dateRange.toMonth + 1,
      1,
    );

    const filteredRows = funnel.rows.filter((row) => {
      if (!row.demo_date) return false;
      const d = new Date(row.demo_date);
      return d >= fromDate && d < toDate;
    });

    const total_demos = filteredRows.length;
    const converted_to_trial = filteredRows.filter((r) => r.lab_name).length;
    const converted_to_paid = filteredRows.filter((r) => r.billing_status === "active").length;

    return {
      ...funnel,
      total_demos,
      converted_to_trial,
      converted_to_paid,
      demo_to_trial_rate: total_demos > 0 ? (converted_to_trial / total_demos) * 100 : 0,
      trial_to_paid_rate: converted_to_trial > 0 ? (converted_to_paid / converted_to_trial) * 100 : 0,
      monthly: filteredMonthly,
      weekly: filteredWeekly,
      rows: filteredRows,
    };
  }, [funnel, dateRange]);

  if (!isSuperAdmin) {
    return (
      <div>
        <div className="page-header"><h1>Analytics</h1></div>
        <p className="text-muted">Access denied.</p>
      </div>
    );
  }

  if (isLoading) {
    return (
      <div>
        <div className="page-header"><h1>Analytics</h1></div>
        <div className="skeleton" style={{ height: 400 }} />
      </div>
    );
  }

  if (!filtered) {
    return (
      <div>
        <div className="page-header"><h1>Analytics</h1></div>
        <p className="text-muted">Could not load analytics data.</p>
      </div>
    );
  }

  const periods = periodView === "monthly" ? filtered.monthly : filtered.weekly;
  const overallRate = filtered.total_demos > 0
    ? ((filtered.converted_to_paid / filtered.total_demos) * 100).toFixed(1)
    : "0";

  const maxDemos = Math.max(1, ...periods.map((p) => p.demos));
  const maxTrials = Math.max(1, ...periods.map((p) => p.trials));
  const maxPaid = Math.max(1, ...periods.map((p) => p.paid));

  const leadQuery = leadSearch.trim().toLowerCase();
  const searchedRows = leadQuery
    ? filtered.rows.filter((r) =>
        [r.email, r.demo_source, r.lab_name].some((f) => (f || "").toLowerCase().includes(leadQuery)))
    : filtered.rows;
  const stageOf = (r: (typeof filtered.rows)[number]) => r.billing_status || "demo";
  const leadRows = leadStage === "all" ? searchedRows : searchedRows.filter((r) => stageOf(r) === leadStage);
  const visibleRows = leadRows.slice(0, leadsShown);
  const hasMoreLeads = leadsShown < leadRows.length;

  return (
    <div>
      <div className="page-header">
        <h1>Analytics</h1>
        <MonthPicker
          value={dateRange}
          onChange={setDateRange}
          onClear={() => setDateRange(null)}
        />
      </div>

      <RevenueOverview />

      <h2 className="saas-section-title saas-funnel-title">Demo funnel</h2>

      {/* Funnel summary */}
      <div className="analytics-funnel-bar">
        <div className="analytics-funnel-step">
          <div className="analytics-funnel-count">{filtered.total_demos}</div>
          <div className="analytics-funnel-label">Demos</div>
        </div>
        <div className="analytics-funnel-arrow">
          <ArrowRight size={16} />
          <span className="analytics-funnel-rate">{filtered.demo_to_trial_rate.toFixed(0)}%</span>
        </div>
        <div className="analytics-funnel-step">
          <div className="analytics-funnel-count">{filtered.converted_to_trial}</div>
          <div className="analytics-funnel-label">Trials</div>
        </div>
        <div className="analytics-funnel-arrow">
          <ArrowRight size={16} />
          <span className="analytics-funnel-rate">{filtered.trial_to_paid_rate.toFixed(0)}%</span>
        </div>
        <div className="analytics-funnel-step">
          <div className="analytics-funnel-count">{filtered.converted_to_paid}</div>
          <div className="analytics-funnel-label">Paid</div>
        </div>
      </div>

      {/* Stat cards */}
      <div className="stats-grid" style={{ marginBottom: 24 }}>
        <div className="stat-card info">
          <div className="stat-icon-wrap"><Users size={20} /></div>
          <div className="stat-value">{filtered.total_demos}</div>
          <div className="stat-label">Total Demos</div>
        </div>
        <div className="stat-card info">
          <div className="stat-icon-wrap"><UserCheck size={20} /></div>
          <div className="stat-value">{filtered.converted_to_trial}</div>
          <div className="stat-label">Converted to Trial</div>
        </div>
        <div className="stat-card info">
          <div className="stat-icon-wrap"><CreditCard size={20} /></div>
          <div className="stat-value">{filtered.converted_to_paid}</div>
          <div className="stat-label">Converted to Paid</div>
        </div>
        <div className="stat-card info">
          <div className="stat-icon-wrap"><TrendingUp size={20} /></div>
          <div className="stat-value">{overallRate}%</div>
          <div className="stat-label">Overall Conversion</div>
        </div>
      </div>

      {/* Period breakdown */}
      <div className="card" style={{ marginBottom: 24 }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 16 }}>
          <h2 style={{ margin: 0 }}>
            <Calendar size={18} style={{ marginRight: 8, verticalAlign: "text-bottom" }} />
            Conversions by {periodView === "monthly" ? "Month" : "Week"}
          </h2>
          <div className="view-toggle">
            <button
              className={`view-toggle-btn${periodView === "monthly" ? " active" : ""}`}
              onClick={() => setPeriodView("monthly")}
            >
              Month
            </button>
            <button
              className={`view-toggle-btn${periodView === "weekly" ? " active" : ""}`}
              onClick={() => setPeriodView("weekly")}
            >
              Week
            </button>
          </div>
        </div>

        {periods.length === 0 ? (
          <p className="text-muted">No data for this period.</p>
        ) : (
          <div className="table-scroll mobile-cards">
            <table>
              <thead>
                <tr>
                  <th>Period</th>
                  <th style={{ textAlign: "right" }}>Demos</th>
                  <th style={{ textAlign: "right" }}>Trials</th>
                  <th style={{ textAlign: "right" }}>Paid</th>
                  <th style={{ textAlign: "right" }}>Demo&rarr;Trial</th>
                  <th style={{ textAlign: "right" }}>Trial&rarr;Paid</th>
                </tr>
              </thead>
              <tbody>
                {periods.map((p) => (
                  <tr key={p.period}>
                    <td data-label="Period">{formatPeriodLabel(p.period)}</td>
                    {barCell("Demos", p.demos, maxDemos, "var(--primary-500)")}
                    {barCell("Trials", p.trials, maxTrials, "var(--warning-500)")}
                    {barCell("Paid", p.paid, maxPaid, "var(--success-500)")}
                    <td data-label="Demo → Trial" style={{ textAlign: "right" }}>
                      {p.demos > 0 ? `${((p.trials / p.demos) * 100).toFixed(0)}%` : "-"}
                    </td>
                    <td data-label="Trial → Paid" style={{ textAlign: "right" }}>
                      {p.trials > 0 ? `${((p.paid / p.trials) * 100).toFixed(0)}%` : "-"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <LeadSources rows={filtered.rows} />

      {/* Lead detail table */}
      <div className="card">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 16 }}>
          <h2 style={{ margin: 0 }}>All Leads</h2>
          <span className="text-muted" style={{ fontSize: "var(--text-sm)" }}>
            {leadRows.length === filtered.rows.length
              ? `${filtered.rows.length} total`
              : `${leadRows.length} of ${filtered.rows.length}`}
          </span>
        </div>
        {filtered.rows.length > 0 && (
          <>
            <div className="list-tools">
              <ListSearch
                value={leadSearch}
                onChange={setLeadSearch}
                placeholder="Search email, source or lab..."
                label="Search leads"
              />
            </div>
            <FilterChips
              label="Filter leads by stage"
              selected={leadStage}
              onSelect={setLeadStage}
              chips={[
                { key: "all", label: "All", count: searchedRows.length },
                ...LEAD_STAGES.map((st) => ({
                  ...st,
                  count: searchedRows.filter((r) => stageOf(r) === st.key).length,
                })),
              ]}
            />
          </>
        )}
        <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Email</th>
                <th>Source</th>
                <th>Demo Date</th>
                <th style={{ textAlign: "right" }}>Logins</th>
                <th>Signup Date</th>
                <th>Lab</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row, i) => (
                <tr key={`${row.email}-${i}`}>
                  <td data-label="Email">{row.email}</td>
                  <td data-label="Source">{row.demo_source || <span className="text-muted">-</span>}</td>
                  <td data-label="Demo Date">{formatDate(row.demo_date)}</td>
                  <td data-label="Logins" style={{ textAlign: "right" }}>{row.demo_logins}</td>
                  <td data-label="Signup Date">{formatDate(row.signup_date)}</td>
                  <td data-label="Lab">{row.lab_name || <span className="text-muted">-</span>}</td>
                  <td data-label="Status">{statusBadge(row.billing_status)}</td>
                </tr>
              ))}
              {visibleRows.length === 0 && (
                <tr>
                  <td colSpan={7} className="text-muted" style={{ textAlign: "center", padding: "var(--space-xl)" }}>
                    {filtered.rows.length === 0 ? "No leads in this period." : "No leads match these filters."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {hasMoreLeads && (
          <div style={{ textAlign: "center", padding: "1rem" }}>
            <button
              className="btn-secondary"
              onClick={() => setLeadsShown((n) => n + LEADS_PAGE_SIZE)}
            >
              Load more ({leadRows.length - leadsShown} remaining)
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
