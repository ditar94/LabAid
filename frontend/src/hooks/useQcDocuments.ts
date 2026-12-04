/**
 * State and actions shared by the QC document popups for reagent lots and
 * cocktail lots: choosing a file, uploading it, marking it as the lot's QC
 * document, and deleting it after a confirmation.
 *
 * The two popups talk to different endpoints (`/documents` and
 * `/cocktail-documents`) but behave the same, so a fix to upload limits,
 * error messages or the delete flow now lands in both at once.
 */
import { useState, type ChangeEvent, type Dispatch, type SetStateAction } from "react";
import api from "../api/client";
import { errorDetail } from "../utils/supplies";

/** The fields both kinds of lot document have. */
export interface QcDocument {
  id: string;
  file_name: string;
  description: string | null;
  is_qc_document: boolean;
}

/** Matches the server's upload limit, so an oversized file is refused before it is sent. */
const MAX_FILE_SIZE_MB = 50;

interface Options<T extends QcDocument> {
  /** API prefix for a single document, e.g. `/documents` or `/cocktail-documents`. */
  documentPath: string;
  setDocuments: Dispatch<SetStateAction<T[]>>;
  refreshDocuments: () => Promise<void>;
  onDocumentsChange?: () => void;
}

/** Upload, QC-flag and delete handlers for one lot's document list. */
export function useQcDocuments<T extends QcDocument>({
  documentPath,
  setDocuments,
  refreshDocuments,
  onDocumentsChange,
}: Options<T>) {
  const [file, setFile] = useState<File | null>(null);
  const [description, setDescription] = useState("");
  const [isQcDocument, setIsQcDocument] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [docSavingId, setDocSavingId] = useState<string | null>(null);
  const [docDeletingId, setDocDeletingId] = useState<string | null>(null);
  const [deletePrompt, setDeletePrompt] = useState<T | null>(null);
  // Changing the key remounts the file input, the only way to clear a chosen file.
  const [inputKey, setInputKey] = useState(0);

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const selected = e.target.files?.[0] || null;
    if (selected && selected.size > MAX_FILE_SIZE_MB * 1024 * 1024) {
      setError(`File exceeds ${MAX_FILE_SIZE_MB}MB limit`);
      setFile(null);
      setInputKey((k) => k + 1);
      return;
    }
    setError(null);
    setFile(selected);
  };

  /**
   * Upload the chosen file to `uploadUrl` and reset the form. Returns false
   * when nothing was uploaded. `skipInvalidate` lets a caller that approves
   * the lot right after refresh the page once, when both steps are done.
   */
  const upload = async (uploadUrl: string, { skipInvalidate = false } = {}) => {
    if (!file) return false;
    setError(null);
    setUploading(true);
    const formData = new FormData();
    formData.append("file", file);
    if (description.trim()) formData.append("description", description.trim());
    if (isQcDocument) formData.append("is_qc_document", "true");
    try {
      await api.post(uploadUrl, formData);
      await refreshDocuments();
      if (!skipInvalidate) onDocumentsChange?.();
      setFile(null);
      setDescription("");
      setIsQcDocument(false);
      setInputKey((k) => k + 1);
      return true;
    } catch (err) {
      setError(errorDetail(err, "Failed to upload file"));
      return false;
    } finally {
      setUploading(false);
    }
  };

  const toggleDocumentQc = async (doc: T) => {
    setError(null);
    setDocSavingId(doc.id);
    try {
      const res = await api.patch<T>(`${documentPath}/${doc.id}`, {
        is_qc_document: !doc.is_qc_document,
      });
      setDocuments((prev) => prev.map((d) => (d.id === doc.id ? res.data : d)));
      onDocumentsChange?.();
    } catch (err) {
      setError(errorDetail(err, "Failed to update document"));
    } finally {
      setDocSavingId(null);
    }
  };

  const confirmDelete = async () => {
    if (!deletePrompt) return;
    setError(null);
    setDocDeletingId(deletePrompt.id);
    try {
      await api.delete(`${documentPath}/${deletePrompt.id}`);
      setDocuments((prev) => prev.filter((d) => d.id !== deletePrompt.id));
      onDocumentsChange?.();
      setDeletePrompt(null);
    } catch (err) {
      setError(errorDetail(err, "Failed to delete document"));
    } finally {
      setDocDeletingId(null);
    }
  };

  return {
    file,
    description,
    setDescription,
    isQcDocument,
    setIsQcDocument,
    error,
    setError,
    uploading,
    docSavingId,
    docDeletingId,
    deletePrompt,
    setDeletePrompt,
    inputKey,
    handleFileChange,
    upload,
    toggleDocumentQc,
    confirmDelete,
  };
}

/** Everything a popup gets back from `useQcDocuments`. */
export type QcDocumentsState<T extends QcDocument> = ReturnType<typeof useQcDocuments<T>>;
