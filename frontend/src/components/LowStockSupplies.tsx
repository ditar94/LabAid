// ── LowStockSupplies — the Dashboard's list of supplies that are low or out ──
// Shown under the low-stock reagents so one card covers everything the lab
// needs to reorder. Uses the same stock and order wording as the Supplies page.

import type { Supply } from "../api/types";
import { ORDER_STATUS_BADGE, orderStatusHint, orderStatusLabel } from "../utils/orders";
import { STOCK_STATUS_BADGE, STOCK_STATUS_LABEL, pluralize, stockStatus } from "../utils/stock";

interface LowStockSuppliesProps {
  supplies: Supply[];
  isMobile: boolean;
  approvalRequired: boolean;
  onOpen: (supplyId: string) => void;
}

/** Table (desktop) or card list (phone) of low supplies; each row opens the supply. */
export default function LowStockSupplies({ supplies, isMobile, approvalRequired, onOpen }: LowStockSuppliesProps) {
  if (supplies.length === 0) return <p className="page-desc">No low stock supplies.</p>;

  const onKey = (e: React.KeyboardEvent, id: string) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      onOpen(id);
    }
  };

  const statusBadges = (s: Supply) => {
    const status = stockStatus(s.on_hand, s.low_stock_threshold);
    return (
      <>
        <span className={`badge ${STOCK_STATUS_BADGE[status]}`}>{STOCK_STATUS_LABEL[status]}</span>
        {s.open_order && (
          <span
            className={`badge ${ORDER_STATUS_BADGE[s.open_order]}`}
            style={{ marginLeft: 6 }}
            title={orderStatusHint(s.open_order, approvalRequired)}
          >
            {orderStatusLabel(s.open_order, approvalRequired)}
          </span>
        )}
      </>
    );
  };

  const inStock = (s: Supply) => `${s.on_hand} ${pluralize(s.unit_name, s.on_hand)}`;

  if (isMobile) {
    return (
      <div className="dash-card-list">
        {supplies.map((s) => (
          <div key={s.id} className="dash-card" onClick={() => onOpen(s.id)} role="button" tabIndex={0} onKeyDown={(e) => onKey(e, s.id)}>
            <div className="dash-card-title">
              {s.name}
              <span style={{ marginLeft: 6, fontSize: "0.7em" }}>{statusBadges(s)}</span>
            </div>
            <div className="dash-card-row"><span>In stock</span><span>{inStock(s)}{s.low_stock_threshold != null ? ` (reorder at ${s.low_stock_threshold})` : ""}</span></div>
            <div className="dash-card-row"><span>Vendor</span><span>{s.vendor || "—"}</span></div>
            <div className="dash-card-row"><span>Location</span><span>{s.location || "—"}</span></div>
          </div>
        ))}
      </div>
    );
  }

  return (
    <table>
      <thead>
        <tr>
          <th>Supply</th>
          <th>Vendor</th>
          <th>In Stock</th>
          <th>Location</th>
          <th>Catalog #</th>
          <th>Status</th>
        </tr>
      </thead>
      <tbody>
        {supplies.map((s) => (
          <tr key={s.id} className="clickable-row" onClick={() => onOpen(s.id)} onKeyDown={(e) => onKey(e, s.id)} role="button" tabIndex={0}>
            <td>
              {s.name}
              {s.category && <span className="inventory-subtitle">{s.category}</span>}
            </td>
            <td>{s.vendor || "—"}</td>
            <td>
              <span className="badge">{inStock(s)}</span>
              {s.low_stock_threshold != null && (
                <span className="text-muted text-xs" style={{ marginLeft: 4 }}>reorder at {s.low_stock_threshold}</span>
              )}
            </td>
            <td>{s.location || "—"}</td>
            <td>{s.catalog_number || "—"}</td>
            <td>{statusBadges(s)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
