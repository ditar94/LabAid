import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ShoppingCart } from "lucide-react";
import api from "../api/client";
import type { ReagentOrder } from "../api/types";
import { useToast } from "../context/ToastContext";
import { formatDay, isReceivableOrder, orderItemLabel } from "../utils/orders";

export interface ReceivedVials {
  antibodyId: string;
  lotId: string;
  quantity: number;
}

interface Props {
  received: ReceivedVials;
  onDone: () => void;
}

/** After vials are received, offers to count them toward an open order for the same antibody. */
export default function OpenOrderPrompt({ received, onDone }: Props) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [saving, setSaving] = useState(false);

  const { data: orders = [] } = useQuery({
    queryKey: ["orders", "for-antibody", received.antibodyId],
    queryFn: () =>
      api.get<ReagentOrder[]>("/orders/", { params: { open_only: true, antibody_id: received.antibodyId } }).then((r) => r.data),
  });
  const order = orders.find(isReceivableOrder);
  if (!order) return null;

  const outstanding = order.quantity - order.quantity_received;
  const quantity = Math.min(received.quantity, outstanding);

  const handleLink = async () => {
    setSaving(true);
    try {
      await api.post(`/orders/${order.id}/receive`, { lot_id: received.lotId, quantity });
      addToast(`Counted ${quantity} vial${quantity === 1 ? "" : "s"} toward the order`, "success");
      queryClient.invalidateQueries({ queryKey: ["orders"] });
      onDone();
    } catch {
      addToast("Could not update the order", "danger");
      setSaving(false);
    }
  };

  return (
    <div className="open-order-prompt" role="status">
      <ShoppingCart size={18} />
      <div className="open-order-prompt-text">
        <strong>This matches an open order for {orderItemLabel(order)}</strong>
        <span>
          {order.quantity_received} of {order.quantity} received
          {order.po_number ? `, PO ${order.po_number}` : ""}
          {order.expected_date ? `, expected ${formatDay(order.expected_date)}` : ""}
        </span>
      </div>
      <div className="action-btns">
        <button className="btn-chip btn-chip-primary" onClick={handleLink} disabled={saving}>
          Count {quantity} toward order
        </button>
        <button className="btn-chip btn-chip-secondary" onClick={onDone}>Not for an order</button>
      </div>
    </div>
  );
}
