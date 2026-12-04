/**
 * All labs: one table across every lab the person manages in their
 * organization, so a network's operations lead can see which site is short,
 * what will expire and what each site has spent without switching labs.
 */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Network } from "lucide-react";
import api from "../api/client";
import type { LabOverviewRow } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import EmptyState from "../components/EmptyState";
import TableSkeleton from "../components/TableSkeleton";
import { errorDetail } from "../utils/supplies";

/** Show an amount as US dollars with cents. */
const money = (amount: string | number) =>
  Number(amount).toLocaleString("en-US", { style: "currency", currency: "USD" });

// ``target`` is the page in that lab that lists what the number counts.
const COUNT_COLUMNS: { key: keyof LabOverviewRow; label: string; warn: boolean; target?: string }[] = [
  { key: "low_stock_reagents", label: "Low reagents", warn: true, target: "/dashboard?open=low" },
  { key: "low_stock_supplies", label: "Low supplies", warn: true, target: "/dashboard?open=low" },
  { key: "expiring_lots", label: "Expiring lots", warn: true, target: "/dashboard?open=expiring" },
  { key: "pending_qc", label: "Pending QC", warn: true, target: "/dashboard?open=pending" },
  { key: "overstocked", label: "Overstocked", warn: true },
  { key: "open_orders", label: "Open orders", warn: false, target: "/orders" },
];

/**
 * Show one row per lab with its counts and spend. Clicking a count switches to that lab and
 * opens the list behind the number.
 */
export default function OrganizationPage() {
  const { switchLab } = useAuth();
  const { addToast } = useToast();
  const navigate = useNavigate();
  const [opening, setOpening] = useState<string | null>(null);
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const { data: rows = [], isLoading, isError } = useQuery<LabOverviewRow[]>({
    queryKey: ["organization-overview", tz],
    queryFn: () => api.get("/organizations/overview", { params: { tz } }).then((r) => r.data),
  });

  const openLab = async (row: LabOverviewRow, target = "/dashboard") => {
    if (row.is_current) {
      navigate(target);
      return;
    }
    setOpening(row.lab_id);
    try {
      await switchLab(row.lab_id);
      navigate(target);
    } catch (err) {
      addToast(errorDetail(err, "Couldn't open that lab"), "danger");
    } finally {
      setOpening(null);
    }
  };

  const total = (key: keyof LabOverviewRow) => rows.reduce((sum, r) => sum + Number(r[key]), 0);
  const unpriced = total("unpriced_orders_this_month");

  return (
    <div>
      <div className="page-header">
        <h1>All labs</h1>
      </div>
      <p className="page-desc">
        Stock, QC and this month's spend for each lab you manage. Select a number to open that lab's list.
      </p>

      {isLoading ? (
        <TableSkeleton rows={3} cols={8} />
      ) : isError ? (
        <p className="text-muted">Could not load your labs. Refresh the page to try again.</p>
      ) : rows.length === 0 ? (
        <EmptyState
          icon={Network}
          title="No labs to show"
          description="This page lists labs where you're a lab admin or supervisor."
        />
      ) : (
        <div className="table-scroll mobile-cards">
          <table className="org-overview-table">
            <thead>
              <tr>
                <th>Lab</th>
                {COUNT_COLUMNS.map((c) => <th key={c.key} className="numeric">{c.label}</th>)}
                <th className="numeric">Spend this month</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.lab_id}>
                  <td data-label="Lab" className="org-overview-lab">
                    {r.lab_name}
                    {r.is_current && <span className="badge badge-blue org-overview-current">Current</span>}
                  </td>
                  {COUNT_COLUMNS.map((c) => {
                    const value = Number(r[c.key]);
                    return (
                      <td key={c.key} data-label={c.label} className={`numeric${c.warn && value > 0 ? " org-overview-flag" : ""}`}>
                        {c.target && value > 0 ? (
                          <button
                            type="button"
                            className="org-overview-count"
                            onClick={() => openLab(r, c.target)}
                            disabled={opening !== null}
                            aria-label={`${c.label} in ${r.lab_name}: ${value}, open list`}
                          >
                            {value}
                          </button>
                        ) : (
                          value
                        )}
                      </td>
                    );
                  })}
                  <td data-label="Spend this month" className="numeric">{money(r.spend_this_month)}</td>
                  <td className="action-btns">
                    {!r.is_current && (
                      <button className="btn-sm btn-secondary" onClick={() => openLab(r)} disabled={opening !== null}>
                        {opening === r.lab_id ? "Opening…" : "Open lab"}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
            {rows.length > 1 && (
              <tfoot>
                <tr className="org-overview-total">
                  <td data-label="Lab">All {rows.length} labs</td>
                  {COUNT_COLUMNS.map((c) => <td key={c.key} data-label={c.label} className="numeric">{total(c.key)}</td>)}
                  <td data-label="Spend this month" className="numeric">{money(total("spend_this_month"))}</td>
                  <td></td>
                </tr>
              </tfoot>
            )}
          </table>
        </div>
      )}
      {unpriced > 0 && (
        <p className="text-muted text-xs">
          {unpriced} {unpriced === 1 ? "order" : "orders"} this month had no price entered, so spend may be higher.
        </p>
      )}
    </div>
  );
}
