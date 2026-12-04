/**
 * Documents popup for a prepared cocktail lot. Works like the reagent-lot
 * popup, but a cocktail lot is re-verified each time it is renewed, so its
 * documents are grouped by preparation period (initial, renewal #1, ...)
 * and new uploads are filed under the current renewal.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import api from "../api/client";
import type { CocktailLotDocument } from "../api/types";
import { openCocktailDocumentInNewTab } from "../utils/documents";
import { useQcDocuments } from "../hooks/useQcDocuments";
import { Modal } from "./Modal";
import { DeleteDocumentPrompt, DocumentItem, DocumentUploadFields } from "./QcDocuments";

interface Props {
  cocktailLotId: string;
  renewalCount: number;
  isOpen: boolean;
  onClose: () => void;
  onDocumentsChange?: () => void;
}

/** Documents popup for one cocktail lot, grouped by renewal period. */
export function CocktailDocumentModal({ cocktailLotId, renewalCount, isOpen, onClose, onDocumentsChange }: Props) {
  const [documents, setDocuments] = useState<CocktailLotDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);

  const refreshDocuments = useCallback(async () => {
    setLoadingDocs(true);
    try {
      const res = await api.get<CocktailLotDocument[]>(`/cocktail-documents/lots/${cocktailLotId}`);
      setDocuments(res.data);
    } catch {
      // Keep stale docs visible
    } finally {
      setLoadingDocs(false);
    }
  }, [cocktailLotId]);

  useEffect(() => {
    if (isOpen) {
      refreshDocuments();
    }
  }, [isOpen, refreshDocuments]);

  const docs = useQcDocuments<CocktailLotDocument>({
    documentPath: "/cocktail-documents",
    setDocuments,
    refreshDocuments,
    onDocumentsChange,
  });

  // Group documents by renewal_number, sorted descending (newest period first)
  const groupedDocs = useMemo(() => {
    const groups = new Map<number, CocktailLotDocument[]>();
    for (const doc of documents) {
      const rn = doc.renewal_number ?? 0;
      if (!groups.has(rn)) groups.set(rn, []);
      groups.get(rn)!.push(doc);
    }
    // Sort groups descending by renewal number
    return [...groups.entries()].sort((a, b) => b[0] - a[0]);
  }, [documents]);

  const hasMultiplePeriods = groupedDocs.length > 1 || (groupedDocs.length === 1 && groupedDocs[0][0] > 0);

  if (!isOpen) return null;

  const handleDownload = (docId: string) => {
    docs.setError(null);
    openCocktailDocumentInNewTab(docId);
  };

  const periodLabel = (rn: number) => {
    if (rn === 0) return "Initial Preparation";
    return `Renewal #${rn}`;
  };

  const renderDocItem = (doc: CocktailLotDocument) => (
    <DocumentItem key={doc.id} doc={doc} docs={docs} onOpen={handleDownload} />
  );

  return (
    <Modal onClose={onClose} ariaLabel="Cocktail Lot Documents">
      <div className="modal-content">
        <h2>Documents</h2>

        <div className="document-list">
          {loadingDocs && documents.length === 0 && <p className="page-desc">Loading documents...</p>}

          {hasMultiplePeriods
            ? groupedDocs.map(([rn, periodDocs]) => (
                <div key={rn} style={{ marginBottom: "0.75rem" }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "0.5rem",
                      marginBottom: "0.25rem",
                      paddingBottom: "0.25rem",
                      borderBottom: "1px solid var(--border)",
                    }}
                  >
                    <strong style={{ fontSize: "0.85rem" }}>{periodLabel(rn)}</strong>
                    {rn === renewalCount && (
                      <span className="badge badge-blue" style={{ fontSize: "0.7em" }}>Current</span>
                    )}
                  </div>
                  {periodDocs.map(renderDocItem)}
                </div>
              ))
            : documents.map(renderDocItem)}

          {!loadingDocs && documents.length === 0 && <p>No documents uploaded.</p>}
        </div>

        <div className="upload-form">
          <h3>
            Upload New Document
            {renewalCount > 0 && (
              <span style={{ fontWeight: 400, fontSize: "0.8em", color: "var(--text-secondary)", marginLeft: 8 }}>
                (Renewal #{renewalCount})
              </span>
            )}
          </h3>
          <DocumentUploadFields docs={docs} />
          <div className="action-btns" style={{ marginTop: "0.5rem" }}>
            <button
              onClick={() => docs.upload(`/cocktail-documents/lots/${cocktailLotId}`)}
              disabled={!docs.file || docs.uploading}
            >
              {docs.uploading ? "Uploading..." : "Upload"}
            </button>
          </div>
          {docs.error && <p className="error">{docs.error}</p>}
        </div>

        <button onClick={onClose} style={{ marginTop: "var(--space-lg)", width: "100%" }}>
          Done
        </button>
      </div>
      <DeleteDocumentPrompt docs={docs} />
    </Modal>
  );
}
