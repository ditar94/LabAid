/** Order documents: type labels and upload, shared by the documents dialog and the receive dialog. */

import api from "../api/client";
import type { OrderDocType, ReagentOrderDocument } from "../api/types";

export const ORDER_DOC_TYPE_LABEL: Record<OrderDocType, string> = {
  packing_slip: "Packing slip",
  invoice: "Invoice",
  coa: "Certificate of analysis",
  quote: "Quote",
  other: "Other",
};

/** File types the server accepts for order documents. */
export const ACCEPT = ".pdf,.jpg,.jpeg,.png,.gif,.webp,.csv,.xlsx,.xls,.doc,.docx";

/** Upload one file to an order; used here and by the receive dialog for the packing slip. */
export async function uploadOrderDocument(orderId: string, file: File, docType: OrderDocType): Promise<ReagentOrderDocument> {
  const form = new FormData();
  form.append("file", file);
  form.append("doc_type", docType);
  const res = await api.post<ReagentOrderDocument>(`/orders/${orderId}/documents`, form);
  return res.data;
}
