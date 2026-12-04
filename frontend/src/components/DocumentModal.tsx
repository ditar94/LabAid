/**
 * Documents popup for a reagent lot: list, open, QC-flag and delete its
 * documents, upload new ones, and (from the QC flow) upload and approve the
 * lot in one step, enforcing the lab's "QC document required" setting.
 */
import { useCallback, useEffect, useState } from "react";
import api from "../api/client";
import type { Lot, LotDocument } from "../api/types";
import { openDocumentInNewTab } from "../utils/documents";
import { useQcDocuments } from "../hooks/useQcDocuments";
import { Modal } from "./Modal";
import { DeleteDocumentPrompt, DocumentItem, DocumentUploadFields } from "./QcDocuments";

interface Props {
  lot: Lot;
  qcDocRequired?: boolean;
  onClose: () => void;
  onUpload: () => void;
  onUploadAndApprove?: () => Promise<void>;
  onDocumentsChange?: () => void;
}

/** Documents popup for one reagent lot; `onUploadAndApprove` adds the QC approval step. */
export default function DocumentModal({ lot, qcDocRequired = false, onClose, onUpload, onUploadAndApprove, onDocumentsChange }: Props) {
  const [documents, setDocuments] = useState<LotDocument[]>(lot.documents || []);

  useEffect(() => {
    setDocuments(lot.documents || []);
  }, [lot]);

  const refreshDocuments = useCallback(async () => {
    const res = await api.get<LotDocument[]>(`/documents/lots/${lot.id}`);
    setDocuments(res.data);
  }, [lot.id]);

  useEffect(() => {
    refreshDocuments().catch(() => {
      // Keep stale docs visible if refresh fails
    });
  }, [refreshDocuments]);

  const docs = useQcDocuments<LotDocument>({
    documentPath: "/documents",
    setDocuments,
    refreshDocuments,
    onDocumentsChange,
  });
  const { file, isQcDocument, uploading, setError } = docs;
  const uploadUrl = `/documents/lots/${lot.id}`;

  const handleDownload = async (docId: string) => {
    setError(null);
    try {
      await openDocumentInNewTab(docId);
    } catch (err: any) {
      setError(err?.message || "Failed to open document");
    }
  };

  const handleUpload = async () => {
    try {
      if (await docs.upload(uploadUrl)) onUpload();
    } catch (err: any) {
      setError(err.message || "Upload failed");
    }
  };

  const handleUploadAndApprove = async () => {
    const hasExistingQcDoc = documents.some((doc) => doc.is_qc_document);
    try {
      if (file) {
        if (qcDocRequired && !isQcDocument && !hasExistingQcDoc) {
          setError("Your lab requires a QC document to approve this lot. Check \"This is a lot verification/QC document\" first.");
          return;
        }
        if (!(await docs.upload(uploadUrl, { skipInvalidate: true }))) return;
      } else if (qcDocRequired && !hasExistingQcDoc) {
        setError("A QC document must be uploaded or marked as QC before approval.");
        return;
      }

      if (onUploadAndApprove) {
        await onUploadAndApprove();
      }
    } catch (err: any) {
      setError(err?.message || "Upload succeeded, but approval failed");
    }
  };

  return (
    <Modal onClose={onClose} ariaLabel={`Documents for Lot ${lot.lot_number}`}>
      <div className="modal-content">
        <h2>Documents for Lot {lot.lot_number}</h2>
        <div className="document-list">
          {documents.map((doc) => (
            <DocumentItem key={doc.id} doc={doc} docs={docs} onOpen={handleDownload} />
          ))}
          {documents.length === 0 && <p>No documents uploaded.</p>}
        </div>
        <div className="upload-form">
          <h3>Upload New Document</h3>
          <DocumentUploadFields docs={docs} />
          <div className="action-btns" style={{ marginTop: "0.5rem" }}>
            <button onClick={handleUpload} disabled={!file || uploading}>
              {uploading ? "Uploading..." : "Upload"}
            </button>
            {onUploadAndApprove && (
              <button
                className="btn-success"
                onClick={handleUploadAndApprove}
                disabled={uploading || (!file && !documents.some((doc) => doc.is_qc_document))}
              >
                {uploading ? "Uploading..." : file ? "Upload & Approve" : "Approve Lot"}
              </button>
            )}
          </div>
          {docs.error && <p className="error">{docs.error}</p>}
        </div>
        <button onClick={onClose} className={onUploadAndApprove ? "btn-secondary" : ""} style={{ marginTop: "var(--space-lg)", width: onUploadAndApprove ? undefined : "100%" }}>
          {onUploadAndApprove ? "Cancel" : "Done"}
        </button>
      </div>
      <DeleteDocumentPrompt docs={docs} />
    </Modal>
  );
}
