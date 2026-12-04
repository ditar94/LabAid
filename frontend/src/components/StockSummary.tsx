/** Shared stock display for reagent and supply cards, so stock and its status read the same everywhere. */

import { STOCK_STATUS_BADGE, STOCK_STATUS_LABEL, pluralize, stockLevelsText, stockStatus } from "../utils/stock";

interface StockSummaryProps {
  /** Usable units in stock. */
  count: number;
  /** Singular unit name, e.g. "vial" or "box". */
  unit: string;
  /** Reorder level in the same unit; null when the lab hasn't set one. */
  reorderAt: number | null | undefined;
  /** Max stock in the same unit; null when the lab hasn't set one. */
  maxAt?: number | null;
  /** Optional extra line, e.g. "2 cases + 3 boxes". */
  detail?: string | null;
}

/**
 * Stock at a glance: a big count with its unit, the reorder level and max in
 * small type underneath, and an OK / Low / Out / Overstocked chip. Used on antibody and supply
 * cards so both read the same way.
 */
export default function StockSummary({ count, unit, reorderAt, maxAt, detail }: StockSummaryProps) {
  const status = stockStatus(count, reorderAt, maxAt);
  const showChip = reorderAt != null || maxAt != null || status === "out";
  return (
    <div className="stock-summary" data-status={status}>
      <div>
        <div className="stock-summary-count">
          <span className="stock-summary-number">{count}</span>
          <span className="stock-summary-unit">{pluralize(unit, count)} in stock</span>
        </div>
        <div className="stock-summary-sub">
          {stockLevelsText(reorderAt, maxAt)}
          {detail ? ` · ${detail}` : ""}
        </div>
      </div>
      {showChip && <span className={`badge ${STOCK_STATUS_BADGE[status]} stock-summary-chip`}>{STOCK_STATUS_LABEL[status]}</span>}
    </div>
  );
}
