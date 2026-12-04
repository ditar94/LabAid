// ── SupplyImportModal — set up or edit many supplies from a spreadsheet ──────
// Download the lab's list (or a starter sheet), edit it in Excel or Sheets,
// upload it, check the preview, then import. Nothing is saved until every
// row is valid, so a sheet is never half-imported.

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { SupplyImportResult } from "../api/types";
import { useToast } from "../context/ToastContext";
import { Modal } from "./Modal";
import { downloadFile } from "../utils/download";
import { errorDetail } from "../utils/supplies";
import { pluralize } from "../utils/stock";

const ACTION_LABEL = { create: "New", update: "Update", unchanged: "No change" } as const;
const ACTION_BADGE = { create: "badge-green", update: "badge-blue", unchanged: "badge-muted" } as const;

/**
 * Send the sheet to the server: with `apply` false it only checks the rows and returns a
 * preview; with `apply` true it saves them.
 */
async function upload(file: File, apply: boolean): Promise<SupplyImportResult> {
  const form = new FormData();
  form.append("file", file);
  const res = await api.post<SupplyImportResult>("/supplies/import", form, { params: { apply } });
  return res.data;
}

/**
 * Download the current list or a starter sheet, upload an edited one, preview each row's
 * change (new, update, no change) and errors, and import only when there are none.
 */
export default function SupplyImportModal({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<SupplyImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const download = async () => {
    try {
      await downloadFile("/supplies/export.csv", "Supplies.csv");
    } catch {
      addToast("Download failed", "danger");
    }
  };

  const choose = async (picked: File | null) => {
    setFile(picked);
    setPreview(null);
    setError(null);
    if (!picked) return;
    setBusy(true);
    try {
      setPreview(await upload(picked, false));
    } catch (err) {
      setError(errorDetail(err, "Could not read the file"));
    } finally {
      setBusy(false);
    }
  };

  const apply = async () => {
    if (!file || !preview) return;
    setBusy(true);
    setError(null);
    try {
      const result = await upload(file, true);
      const parts = [
        result.created && `${result.created} added`,
        result.updated && `${result.updated} updated`,
        result.counted && `${result.counted} ${pluralize("count", result.counted)} recorded`,
      ].filter(Boolean);
      addToast(parts.length ? `Supplies imported: ${parts.join(", ")}` : "Nothing to change", "success");
      queryClient.invalidateQueries({ queryKey: ["supplies"] });
      onClose();
    } catch (err) {
      setError(errorDetail(err, "Could not import the sheet"));
    } finally {
      setBusy(false);
    }
  };

  const changes = preview ? preview.created + preview.updated + preview.counted : 0;
  const problems = preview?.rows.filter((r) => r.errors.length > 0) ?? [];

  return (
    <Modal onClose={onClose} ariaLabel="Import supplies">
      <div className="modal-content supply-import" onClick={(e) => e.stopPropagation()}>
        <h2>Import supplies from a spreadsheet</h2>
        <ol className="supply-import-steps">
          <li>
            <button type="button" className="btn-link" onClick={download}>Download the supply sheet</button>.
            It lists your current supplies, or two examples to replace if you have none yet.
          </li>
          <li>
            Edit it in Excel or Google Sheets: add rows, change any column, and fill in "In stock now" to record a count.
            Blank cells are left as they are. Save it as CSV.
          </li>
          <li>
            <label htmlFor="supply-import-file">Upload it to check it before anything is saved:</label>
            <input id="supply-import-file" type="file" accept=".csv,text/csv" onChange={(e) => void choose(e.target.files?.[0] ?? null)} />
          </li>
        </ol>

        {busy && !preview && <p className="text-muted">Checking the sheet...</p>}
        {preview && (
          <>
            <p className="supply-import-summary">
              {preview.errors > 0
                ? `${preview.errors} ${pluralize("row", preview.errors)} ${preview.errors === 1 ? "needs" : "need"} fixing before you can import.`
                : changes === 0
                  ? "Everything in the sheet already matches. Nothing to import."
                  : [
                      preview.created && `${preview.created} new`,
                      preview.updated && `${preview.updated} updated`,
                      preview.counted && `${preview.counted} ${pluralize("count", preview.counted)}`,
                    ].filter(Boolean).join(", ") + "."}
            </p>
            {preview.ignored_columns.length > 0 && (
              <p className="field-hint">Ignored columns: {preview.ignored_columns.join(", ")}</p>
            )}
            <div className="supply-import-table">
              <table>
                <thead>
                  <tr><th>Row</th><th>Name</th><th>What happens</th></tr>
                </thead>
                <tbody>
                  {(problems.length > 0 ? problems : preview.rows).map((r) => (
                    <tr key={r.row} className={r.errors.length ? "supply-import-error" : undefined}>
                      <td>{r.row}</td>
                      <td>{r.name ?? "—"}</td>
                      <td>
                        {r.errors.length > 0 ? (
                          r.errors.join(". ")
                        ) : (
                          <>
                            <span className={`badge ${ACTION_BADGE[r.action]}`}>{ACTION_LABEL[r.action]}</span>
                            {r.changes.length > 0 && ` ${r.changes.join(", ")}`}
                            {r.in_stock != null && `${r.changes.length ? " ·" : ""} in stock: ${r.in_stock}`}
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {problems.length > 0 && (
              <p className="field-hint">Fix these rows in the sheet, save it, and upload it again.</p>
            )}
          </>
        )}
        {error && <p className="error">{error}</p>}
        <div className="action-btns">
          <button type="button" disabled={busy || !preview || preview.errors > 0 || changes === 0} onClick={apply}>
            {busy && preview ? "Importing..." : "Import"}
          </button>
          <button type="button" className="btn-secondary" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </Modal>
  );
}
