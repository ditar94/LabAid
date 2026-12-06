// ── OrderDocumentsModal — packing slips, invoices and COAs for one order ─────
// Everyone in the lab can open them; anyone who can receive can upload. The
// uploader or a supervisor can delete one.

import { useRef, useState, type ChangeEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText } from "lucide-react";
import api from "../api/client";
import type { OrderDocType, ReagentOrder, ReagentOrderDocument } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { Modal } from "./Modal";
import { formatDate } from "../utils/format";
import { openOrderDocumentInNewTab } from "../utils/documents";
import { ACCEPT, ORDER_DOC_TYPE_LABEL, uploadOrderDocument } from "../utils/orderDocuments";
import { orderItemLabel } from "../utils/orders";

/** List an order's documents and let users upload more or delete one, within the roles above. */
export default function OrderDocumentsModal({ order, onClose }: { order: ReagentOrder; onClose: () => void }) {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [docType, setDocType] = useState<OrderDocType>("packing_slip");
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  // Deleting takes a second click on the same button, so a stray tap can't remove an invoice.
  const [confirmingDelete, setConfirmingDelete] = useState<string | null>(null);
  const isApprover = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const canUpload = isApprover || user?.role === "tech";

  const { data: docs = [], isSuccess } = useQuery({
    queryKey: ["order-documents", order.id],
    queryFn: () => api.get<ReagentOrderDocument[]>(`/orders/${order.id}/documents`).then((r) => r.data),
  });

  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ["order-documents", order.id] });
    queryClient.invalidateQueries({ queryKey: ["orders"] });
  };

  const handleFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      await uploadOrderDocument(order.id, file, docType);
      addToast(`${ORDER_DOC_TYPE_LABEL[docType]} saved`, "success");
      refresh();
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
      addToast(typeof detail === "string" ? detail : "Upload failed", "danger");
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async (doc: ReagentOrderDocument) => {
    try {
      await api.delete(`/orders/documents/${doc.id}`);
      addToast("Document deleted", "success");
      refresh();
    } catch {
      addToast("Could not delete the document", "danger");
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel="Order documents">
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>Documents</h2>
        <p className="page-desc">
          {orderItemLabel(order)}{order.po_number ? ` · PO ${order.po_number}` : ""}{order.vendor ? ` · ${order.vendor}` : ""}
        </p>
        {isSuccess && docs.length === 0 && <p className="text-muted order-docs-empty">No documents yet.</p>}
        {docs.length > 0 && (
          <ul className="order-docs">
            {docs.map((d) => (
              <li key={d.id} className="order-doc">
                <FileText size={18} aria-hidden />
                <button type="button" className="btn-link order-doc-name" onClick={() => openOrderDocumentInNewTab(d.id)}>
                  {d.file_name}
                </button>
                <span className="badge badge-muted">{ORDER_DOC_TYPE_LABEL[d.doc_type] ?? d.doc_type}</span>
                <span className="text-muted text-sm">{[d.uploaded_by_name, d.created_at ? formatDate(d.created_at) : null].filter(Boolean).join(", ")}</span>
                {(d.user_id === user?.id || isApprover) && (
                  <button
                    type="button"
                    className={`btn-sm ${confirmingDelete === d.id ? "btn-danger" : "btn-secondary"}`}
                    onClick={() => (confirmingDelete === d.id ? handleDelete(d) : setConfirmingDelete(d.id))}
                  >
                    {confirmingDelete === d.id ? "Confirm delete" : "Delete"}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
        {canUpload && (
          <div className="order-docs-upload">
            <select aria-label="Document type" value={docType} onChange={(e) => setDocType(e.target.value as OrderDocType)}>
              {(Object.keys(ORDER_DOC_TYPE_LABEL) as OrderDocType[]).map((t) => (
                <option key={t} value={t}>{ORDER_DOC_TYPE_LABEL[t]}</option>
              ))}
            </select>
            <button type="button" className="btn-chip btn-chip-primary" onClick={() => fileInput.current?.click()} disabled={uploading}>
              {uploading ? "Uploading..." : "Upload file"}
            </button>
            <input ref={fileInput} type="file" accept={ACCEPT} onChange={handleFile} hidden aria-label="Choose a file to upload" />
          </div>
        )}
        <div className="action-btns">
          <button type="button" className="btn-secondary" onClick={onClose}>Close</button>
        </div>
      </div>
    </Modal>
  );
}
