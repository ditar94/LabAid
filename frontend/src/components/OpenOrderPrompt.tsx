/**
 * After vials are received from a scan, ties them to the order they came from, so the order
 * shows as received without anyone updating it by hand.
 */

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ShoppingCart } from "lucide-react";
import api from "../api/client";
import type { ReagentOrder } from "../api/types";
import { useToast } from "../context/ToastContext";
import { countToward, type Counted, type OrderMatch } from "../utils/orderMatch";
import { formatDate } from "../utils/format";
import { formatDay, orderItemLabel } from "../utils/orders";

/** "1 vial" or "3 vials". */
const vials = (n: number) => `${n} vial${n === 1 ? "" : "s"}`;

/** One line describing an order to choose from: how much arrived, the PO and the expected date. */
function orderDetails(order: ReagentOrder): string {
  return [
    `${order.quantity_received} of ${order.quantity} received`,
    order.po_number ? `PO ${order.po_number}` : null,
    order.expected_date ? `expected ${formatDay(order.expected_date)}` : null,
  ].filter(Boolean).join(", ");
}

/** Banner for an OrderMatch: confirms an automatic count with Undo, or asks which order the vials are for. */
export default function OpenOrderPrompt({ match, onDone }: { match: OrderMatch; onDone: () => void }) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [counted, setCounted] = useState<Counted | null>("counted" in match ? match.counted : null);
  const [saving, setSaving] = useState(false);
  const { received } = match;

  const handlePick = async (order: ReagentOrder) => {
    setSaving(true);
    try {
      setCounted(await countToward(order, received));
      queryClient.invalidateQueries({ queryKey: ["orders"] });
    } catch {
      addToast("Could not update the order", "danger");
    } finally {
      setSaving(false);
    }
  };

  const handleUndo = async () => {
    if (!counted) return;
    setSaving(true);
    try {
      await api.delete(`/orders/${counted.order.id}/receipts/${counted.receiptId}`);
      addToast("Undone. Those vials are no longer counted toward the order.", "success");
      queryClient.invalidateQueries({ queryKey: ["orders"] });
      onDone();
    } catch {
      addToast("Could not undo", "danger");
      setSaving(false);
    }
  };

  if (counted) {
    const complete = counted.order.status === "received";
    return (
      <div className="open-order-prompt" role="status">
        <ShoppingCart size={18} />
        <div className="open-order-prompt-text">
          <strong>Counted {vials(counted.quantity)} toward the order for {orderItemLabel(counted.order)}</strong>
          <span>{complete ? "All vials are in, so the order is marked received." : orderDetails(counted.order)}</span>
        </div>
        <div className="action-btns">
          <button className="btn-chip btn-chip-secondary" onClick={handleUndo} disabled={saving}>Undo</button>
          <button className="btn-chip btn-chip-secondary" onClick={onDone} disabled={saving}>Done</button>
        </div>
      </div>
    );
  }

  const choices = "choices" in match ? match.choices : [];
  return (
    <div className="open-order-prompt" role="status">
      <ShoppingCart size={18} />
      <div className="open-order-prompt-text">
        <strong>{received.quantity === 1 ? "Which order is this vial for?" : `Which order are these ${vials(received.quantity)} for?`}</strong>
        <span>{orderItemLabel(choices[0])} has {choices.length} open orders.</span>
      </div>
      <div className="open-order-prompt-choices">
        {choices.map((order) => (
          <div key={order.id} className="open-order-prompt-choice">
            <span>
              {orderDetails(order)}
              {order.requested_by_name ? `, requested by ${order.requested_by_name} on ${formatDate(order.created_at)}` : ""}
            </span>
            <button className="btn-chip btn-chip-primary" onClick={() => handlePick(order)} disabled={saving}>
              Count {Math.min(received.quantity, order.quantity - order.quantity_received)} toward this order
            </button>
          </div>
        ))}
        <button className="btn-chip btn-chip-secondary" onClick={onDone} disabled={saving}>Not for an order</button>
      </div>
    </div>
  );
}
