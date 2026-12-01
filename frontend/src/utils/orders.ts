import type { ReagentOrder, ReagentOrderStatus } from "../api/types";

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

const OPEN_STATUSES: ReagentOrderStatus[] = ["requested", "approved", "ordered", "backordered"];
const RECEIVABLE_STATUSES: ReagentOrderStatus[] = ["approved", "ordered", "backordered"];

export const isOpenOrder = (order: ReagentOrder) => OPEN_STATUSES.includes(order.status);
export const isReceivableOrder = (order: ReagentOrder) => RECEIVABLE_STATUSES.includes(order.status);

export function orderItemLabel(order: ReagentOrder): string {
  return order.antibody_label || order.item_name || "Unnamed item";
}

/** Format a YYYY-MM-DD date in local time (avoids the UTC off-by-one of new Date("YYYY-MM-DD")). */
export function formatDay(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value + "T00:00:00").toLocaleDateString();
}

/** Vials needed to bring sealed stock back up to the reorder point, at least one. */
export function suggestedOrderQuantity(reorderPoint: number | null | undefined, inStock: number): number {
  if (reorderPoint == null) return 1;
  return Math.max(1, reorderPoint - inStock);
}
