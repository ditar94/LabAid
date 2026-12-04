/**
 * Shared wording and rules for orders: status labels, badge colors, plain-language status
 * hints, and which statuses count as open or receivable. Mirrors the server's order_service.
 */

import type { ReagentOrder, ReagentOrderStatus } from "../api/types";
import { pluralize } from "./stock";

export const ORDER_STATUS_LABEL: Record<ReagentOrderStatus, string> = {
  requested: "Requested",
  approved: "Approved",
  rejected: "Rejected",
  ordered: "Ordered",
  backordered: "Backordered",
  received: "Received",
  cancelled: "Cancelled",
};

export const ORDER_STATUS_BADGE: Record<ReagentOrderStatus, string> = {
  requested: "badge-yellow",
  approved: "badge-blue",
  rejected: "badge-red",
  ordered: "badge-purple",
  backordered: "badge-orange",
  received: "badge-green",
  cancelled: "badge-muted",
};

/**
 * The status as people should read it, given whether the lab requires approval.
 * "Requested" on its own left people unsure whether anything had been bought, so the
 * two not-yet-bought statuses say so outright.
 */
export function orderStatusLabel(status: ReagentOrderStatus, approvalRequired: boolean): string {
  if (status === "requested") return approvalRequired ? "Awaiting approval" : "Not ordered yet";
  if (status === "approved") return "Approved, not ordered yet";
  return ORDER_STATUS_LABEL[status];
}

/** One sentence on what a status means, shown as a tooltip on its badge. */
export function orderStatusHint(status: ReagentOrderStatus, approvalRequired: boolean): string {
  switch (status) {
    case "requested":
      return approvalRequired
        ? "Waiting for a supervisor or lab admin to approve it. Nothing has been bought yet."
        : "Someone asked for it, but nobody has ordered it from the vendor yet.";
    case "approved":
      return "Approved. It still needs to be ordered from the vendor.";
    case "ordered":
      return "Ordered from the vendor and on its way.";
    case "backordered":
      return "The vendor is out of stock and will ship it later.";
    case "received":
      return "Delivered and added to inventory.";
    case "rejected":
      return "A supervisor or lab admin turned the request down.";
    case "cancelled":
      return "Cancelled before it arrived.";
  }
}

const OPEN_STATUSES: ReagentOrderStatus[] = ["requested", "approved", "ordered", "backordered"];
const RECEIVABLE_STATUSES: ReagentOrderStatus[] = ["approved", "ordered", "backordered"];

/** Whether an order is still in progress (requested, approved, ordered or backordered). */
export const isOpenOrder = (order: ReagentOrder) => OPEN_STATUSES.includes(order.status);
/** Whether deliveries can be received against this order: approved or later, and not yet closed. */
export const isReceivableOrder = (order: ReagentOrder) => RECEIVABLE_STATUSES.includes(order.status);
/** Same as `isReceivableOrder`, for when only the status is at hand. */
export const isReceivableStatus = (status: ReagentOrderStatus) => RECEIVABLE_STATUSES.includes(status);

/** Name to show for an order: the reagent or supply name, else the free-text item name. */
export function orderItemLabel(order: ReagentOrder): string {
  return order.antibody_label || order.supply_label || order.item_name || "Unnamed item";
}

/** The unit an order is counted in: vials, the supply's pack (case) or unit (box), or none for a free-text item. */
function orderUnit(order: ReagentOrder): string | null {
  if (order.supply_id) return (order.units_per_package && order.supply_package_name) || order.supply_unit_name;
  return order.antibody_id ? "vial" : null;
}

/** An order quantity with its unit: "3 vials", "2 cases (20 boxes)", "4 boxes", or a bare number. */
export function orderQuantityText(order: ReagentOrder, count: number): string {
  const unit = orderUnit(order);
  if (!unit) return String(count);
  const text = `${count} ${pluralize(unit, count)}`;
  if (order.supply_id && order.units_per_package && order.supply_unit_name) {
    const units = count * order.units_per_package;
    return `${text} (${units} ${pluralize(order.supply_unit_name, units)})`;
  }
  return text;
}

/** Format a YYYY-MM-DD date in local time (avoids the UTC off-by-one of new Date("YYYY-MM-DD")). */
export function formatDay(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value + "T00:00:00").toLocaleDateString();
}

/**
 * Vials needed to bring sealed stock back up to the max stock when one is set,
 * else to the reorder point; at least one. Matches the backend's low-stock request.
 */
export function suggestedOrderQuantity(
  reorderPoint: number | null | undefined,
  inStock: number,
  maxStock?: number | null,
): number {
  const target = maxStock ?? reorderPoint;
  if (target == null) return 1;
  return Math.max(1, target - inStock);
}

/** Orders placed with the vendor and not fully received yet: what the lab is waiting on. */
export const isIncomingOrder = (order: ReagentOrder) => order.status === "ordered" || order.status === "backordered";

/** Incoming orders, soonest expected first; orders with no expected date go last. */
export function incomingOrders(orders: ReagentOrder[]): ReagentOrder[] {
  return orders
    .filter(isIncomingOrder)
    .sort((a, b) => (a.expected_date ?? "9999").localeCompare(b.expected_date ?? "9999"));
}

/** Whole days from today (local) until a YYYY-MM-DD date; negative when it has passed. */
export function daysUntil(day: string, today: string): number {
  const ms = new Date(day + "T00:00:00").getTime() - new Date(today + "T00:00:00").getTime();
  return Math.round(ms / 86_400_000);
}

/** "Overdue 2 days", "Due today", "Due tomorrow" or "Due in 5 days" for an expected delivery date. */
export function expectedLabel(day: string | null | undefined, today: string): { text: string; overdue: boolean } | null {
  if (!day) return null;
  const n = daysUntil(day, today);
  if (n < 0) return { text: `Overdue ${-n} day${n === -1 ? "" : "s"}`, overdue: true };
  if (n === 0) return { text: "Due today", overdue: false };
  if (n === 1) return { text: "Due tomorrow", overdue: false };
  return { text: `Due in ${n} days`, overdue: false };
}
