/** Matching vials received on Scan / Search to the antibody's open reagent order. */

import api from "../api/client";
import type { ReagentOrder } from "../api/types";
import { isReceivableOrder } from "./orders";

export interface ReceivedVials {
  antibodyId: string;
  lotId: string;
  quantity: number;
}

export interface Counted {
  order: ReagentOrder;
  receiptId: string;
  quantity: number;
}

/** Count received vials (up to what the order still expects) toward an order, returning the new receipt for Undo. */
export async function countToward(order: ReagentOrder, received: ReceivedVials): Promise<Counted> {
  const quantity = Math.min(received.quantity, order.quantity - order.quantity_received);
  const earlier = new Set(order.receipts.map((r) => r.id));
  const res = await api.post<ReagentOrder>(`/orders/${order.id}/receive`, { lot_id: received.lotId, quantity });
  const receipt = res.data.receipts.find((r) => !earlier.has(r.id));
  return { order: res.data, receiptId: receipt!.id, quantity };
}

export type OrderMatch =
  | { received: ReceivedVials; counted: Counted }
  | { received: ReceivedVials; choices: ReagentOrder[] };

/**
 * Called right after vials are received: matches them to the antibody's open order.
 *
 * With exactly one open order there is nothing to choose, so the vials are
 * counted toward it right away and the banner offers Undo in case they
 * weren't for that order. With several, the user picks one, since a guess
 * could credit the wrong order. Returns null when there is no open order.
 */
export async function matchReceivedToOrder(received: ReceivedVials): Promise<OrderMatch | null> {
  const { data } = await api.get<ReagentOrder[]>("/orders/", { params: { open_only: true, antibody_id: received.antibodyId } });
  const receivable = data.filter(isReceivableOrder);
  if (receivable.length === 0) return null;
  if (receivable.length > 1) return { received, choices: receivable };
  return { received, counted: await countToward(receivable[0], received) };
}
