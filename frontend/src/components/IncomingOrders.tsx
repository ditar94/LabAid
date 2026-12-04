// ── IncomingOrders — what the lab is waiting on ──────────────────────────────
// Orders placed with the vendor and not fully received, soonest first, with
// overdue ones flagged. Anyone can see them; anyone who can receive gets a
// Receive button that adds the vials to inventory against the order.

import { Truck } from "lucide-react";
import type { ReagentOrder } from "../api/types";
import { todayISO } from "../utils/format";
import { ORDER_STATUS_BADGE, ORDER_STATUS_LABEL, expectedLabel, formatDay, incomingOrders, orderItemLabel, orderQuantityText } from "../utils/orders";

interface Props {
  orders: ReagentOrder[];
  /** Omit for users who can't receive (read-only). */
  onReceive?: (order: ReagentOrder) => void;
  emptyText?: string;
}

/**
 * List the orders still to arrive with what, how many, when and from whom, plus a Receive
 * button when `onReceive` is given.
 */
export default function IncomingOrders({ orders, onReceive, emptyText = "No orders on the way." }: Props) {
  const incoming = incomingOrders(orders);
  const today = todayISO();
  if (incoming.length === 0) return <p className="page-desc">{emptyText}</p>;
  return (
    <ul className="incoming-orders" aria-label="Incoming orders">
      {incoming.map((o) => {
        const due = expectedLabel(o.expected_date, today);
        return (
          <li key={o.id} className={`incoming-order${due?.overdue ? " overdue" : ""}`}>
            <Truck size={18} className="incoming-order-icon" aria-hidden />
            <div className="incoming-order-main">
              <div className="incoming-order-title">
                <strong>{orderItemLabel(o)}</strong>
                {o.status === "backordered" && <span className={`badge ${ORDER_STATUS_BADGE[o.status]}`}>{ORDER_STATUS_LABEL[o.status]}</span>}
                {due && <span className={`badge ${due.overdue ? "badge-red" : "badge-blue"}`}>{due.text}</span>}
              </div>
              <div className="incoming-order-meta">
                {[
                  o.quantity_received > 0 ? `${o.quantity_received} of ${orderQuantityText(o, o.quantity)} received` : orderQuantityText(o, o.quantity),
                  o.expected_date ? `expected ${formatDay(o.expected_date)}` : "no expected date",
                  o.vendor,
                  o.po_number ? `PO ${o.po_number}` : null,
                ].filter(Boolean).join(" · ")}
              </div>
            </div>
            {onReceive && (
              <button type="button" className="btn-chip btn-chip-primary" onClick={() => onReceive(o)}>
                Receive
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}

/**
 * Shown when a scanned vial (or the reagent chosen for a new lot) matches an
 * order the lab is waiting on: how many were ordered, how many already
 * arrived, and when the rest is expected.
 */
export function ExpectedOrderNotice({ orders, onReceive }: { orders: ReagentOrder[]; onReceive?: (order: ReagentOrder) => void }) {
  if (orders.length === 0) return null;
  const today = todayISO();
  return (
    <div className="expected-order-notice" role="status">
      <Truck size={18} aria-hidden />
      <div className="expected-order-notice-body">
        <strong>The lab is expecting this reagent</strong>
        {orders.map((o) => {
          const due = expectedLabel(o.expected_date, today);
          return (
            <div key={o.id} className="expected-order-notice-row">
              <span>
                {o.quantity - o.quantity_received} of {orderQuantityText(o, o.quantity)} still expected
                {o.quantity_received > 0 ? ` (${o.quantity_received} received)` : ""}
                {o.expected_date ? `, due ${formatDay(o.expected_date)}` : ""}
                {o.po_number ? `, PO ${o.po_number}` : ""}
                {due?.overdue ? ` · ${due.text}` : ""}
              </span>
              {onReceive && (
                <button type="button" className="btn-chip btn-chip-primary" onClick={() => onReceive(o)}>
                  Receive against this order
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
