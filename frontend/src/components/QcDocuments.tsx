/**
 * The pieces the reagent-lot and cocktail-lot document popups share: one
 * document row, the upload fields, and the delete confirmation. Each popup
 * keeps its own layout (cocktails group documents by renewal; reagent lots
 * can approve on upload) and drives these with `useQcDocuments`.
 */
import type { QcDocument, QcDocumentsState } from "../hooks/useQcDocuments";

/** File types the document endpoints accept. */
const ACCEPTED_FILE_TYPES = ".pdf,.jpg,.jpeg,.png,.gif,.webp,.csv,.xlsx,.xls,.doc,.docx";

interface DocumentItemProps<T extends QcDocument> {
  doc: T;
  docs: QcDocumentsState<T>;
  onOpen: (docId: string) => void;
}

/** One uploaded document: open it, flag it as the QC document, or delete it. */
export function DocumentItem<T extends QcDocument>({ doc, docs, onOpen }: DocumentItemProps<T>) {
  const busy = docs.docSavingId === doc.id || docs.docDeletingId === doc.id;
  return (
    <div className="document-item">
      <a href="#" onClick={(e) => { e.preventDefault(); onOpen(doc.id); }}>
        {doc.file_name}
      </a>
      {doc.is_qc_document && <span className="badge badge-green qc-doc-badge">QC</span>}
      {doc.description && <span className="document-desc">{doc.description}</span>}
      <div className="document-item-actions">
        <button
          className="btn-sm btn-secondary"
          type="button"
          onClick={() => docs.toggleDocumentQc(doc)}
          disabled={busy}
        >
          {docs.docSavingId === doc.id
            ? "Saving..."
            : doc.is_qc_document
            ? "Unmark QC"
            : "Mark as QC"}
        </button>
        <button
          className="btn-sm btn-danger"
          type="button"
          onClick={() => docs.setDeletePrompt(doc)}
          disabled={busy}
        >
          {docs.docDeletingId === doc.id ? "Deleting..." : "Delete"}
        </button>
      </div>
    </div>
  );
}

/** File picker, description and "this is the QC document" checkbox. */
export function DocumentUploadFields<T extends QcDocument>({ docs }: { docs: QcDocumentsState<T> }) {
  return (
    <>
      <input key={docs.inputKey} type="file" accept={ACCEPTED_FILE_TYPES} onChange={docs.handleFileChange} />
      <input
        type="text"
        placeholder="What is this document? (e.g. QC report, CoA)"
        value={docs.description}
        onChange={(e) => docs.setDescription(e.target.value)}
        style={{ width: "100%", marginTop: "0.5rem" }}
      />
      <label style={{ display: "flex", alignItems: "center", gap: 6, marginTop: "0.5rem" }}>
        <input type="checkbox" checked={docs.isQcDocument} onChange={(e) => docs.setIsQcDocument(e.target.checked)} />
        This is a lot verification/QC document
      </label>
    </>
  );
}

/** Confirmation shown over the popup before a document is deleted. */
export function DeleteDocumentPrompt<T extends QcDocument>({ docs }: { docs: QcDocumentsState<T> }) {
  if (!docs.deletePrompt) return null;
  return (
    <div className="modal-overlay" style={{ zIndex: 1001 }} onClick={() => docs.setDeletePrompt(null)}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()}>
        <h2>Delete document?</h2>
        <p className="page-desc">Delete {docs.deletePrompt.file_name}? This cannot be undone.</p>
        <div className="action-btns" style={{ marginTop: "var(--space-lg)" }}>
          <button className="btn-danger" onClick={docs.confirmDelete} disabled={!!docs.docDeletingId}>
            {docs.docDeletingId ? "Deleting..." : "Delete"}
          </button>
          <button className="btn-secondary" onClick={() => docs.setDeletePrompt(null)}>Cancel</button>
        </div>
      </div>
    </div>
  );
}
