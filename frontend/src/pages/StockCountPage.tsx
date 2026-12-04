// ── StockCountPage — enter a physical count of sealed antibody vials ─────────
// Mirrors the printed count sheet: one row per lot per storage unit, grouped
// by unit. Leaving "Counted" blank skips the row and leaves it unchanged.
// Before saving, the user reviews every difference and gives a reason; saving
// brings LabAid in line (vials not found are marked depleted, extra vials are
// received) and logs every counted row.

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardCheck, Printer } from "lucide-react";
import api from "../api/client";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { Modal } from "../components/Modal";
import EmptyState from "../components/EmptyState";
import { downloadCountSheet } from "../utils/download";
import { errorDetail } from "../utils/supplies";

interface CountRow {
  lot_id: string;
  storage_unit_id: string | null;
  location: string;
  antibody: string;
  lot_number: string;
  expiration: string;
  status: string;
  cells: string;
  in_labaid: number;
}

/** One row per lot per storage unit, so the same lot in two fridges is counted separately. */
const rowKey = (r: CountRow) => `${r.lot_id}:${r.storage_unit_id ?? ""}`;

/** Load the count sheet, take the counted numbers, review the differences with a reason, and save. */
export default function StockCountPage() {
  const { user } = useAuth();
  const { addToast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const canSave = !!user && user.role !== "read_only";

  const { data: rows = [], isLoading } = useQuery<CountRow[]>({
    queryKey: ["stock-count-sheet"],
    queryFn: () => api.get("/stock-count/sheet").then((r) => r.data),
  });
  const [counts, setCounts] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [saving, setSaving] = useState(false);

  const groups = useMemo(() => {
    const byLocation = new Map<string, CountRow[]>();
    for (const r of rows) byLocation.set(r.location, [...(byLocation.get(r.location) ?? []), r]);
    return [...byLocation.entries()];
  }, [rows]);

  // Rows with a valid count entered; a blank count means "not counted".
  const entered = rows
    .map((r) => ({ row: r, value: counts[rowKey(r)]?.trim() ?? "" }))
    .filter(({ value }) => value !== "" && /^\d+$/.test(value))
    .map(({ row, value }) => ({ row, counted: parseInt(value, 10) }));
  const changes = entered.filter(({ row, counted }) => counted !== row.in_labaid);
  const missing = changes.reduce((n, { row, counted }) => n + Math.max(0, row.in_labaid - counted), 0);
  const extra = changes.reduce((n, { row, counted }) => n + Math.max(0, counted - row.in_labaid), 0);

  const handlePrint = async () => {
    try {
      await downloadCountSheet();
    } catch {
      addToast("Couldn't download the count sheet", "danger");
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await api.post<{ to_temporary: number }>("/stock-count/", {
        entries: entered.map(({ row, counted }) => ({
          lot_id: row.lot_id,
          storage_unit_id: row.storage_unit_id,
          counted,
        })),
        note: note.trim() || null,
      });
      addToast(
        changes.length
          ? `Count saved. ${changes.length} lot${changes.length === 1 ? "" : "s"} updated.`
          : "Count saved. Everything matched.",
        "success",
      );
      const overflow = res.data.to_temporary;
      if (overflow) {
        addToast(
          `${overflow} extra vial${overflow === 1 ? "" : "s"} didn't fit in ${overflow === 1 ? "its" : "their"} box and went to temporary storage.`,
          "warning",
        );
      }
      setCounts({});
      setNote("");
      setConfirming(false);
      queryClient.invalidateQueries();
    } catch (err) {
      addToast(errorDetail(err, "Couldn't save the count"), "danger");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>
          <ClipboardCheck size={22} style={{ marginRight: 8, verticalAlign: -4 }} />
          Reagent Count
        </h1>
        <div className="filters">
          <button type="button" className="btn-chip btn-chip-secondary" onClick={handlePrint}>
            <Printer size={14} style={{ marginRight: 4, verticalAlign: -2 }} />
            Print count sheet
          </button>
          <button type="button" className="btn-chip btn-chip-secondary" onClick={() => navigate("/inventory")}>
            Back to Reagents
          </button>
        </div>
      </div>

      <p className="text-muted stock-count-intro">
        {canSave ? (
          <>
            Count the sealed vials in each location and enter the number. Rows left blank aren't changed.
            You'll review every difference and give a reason before anything is saved.
          </>
        ) : (
          "Read-only users can view and print the count sheet but can't record a count. Ask a tech or supervisor to enter it."
        )}
      </p>

      {isLoading ? null : rows.length === 0 ? (
        <EmptyState icon={ClipboardCheck} title="Nothing to count" description="No sealed vials are in stock." />
      ) : (
        groups.map(([location, groupRows]) => (
          <section key={location} className="stock-count-group">
            <h3>{location}</h3>
            <div className="table-scroll mobile-cards">
              <table>
                <thead>
                  <tr>
                    <th>Reagent</th>
                    <th>Lot #</th>
                    <th>Expiry</th>
                    <th>Status</th>
                    <th>Cells</th>
                    <th>In LabAid</th>
                    <th>Counted</th>
                    <th>Difference</th>
                  </tr>
                </thead>
                <tbody>
                  {groupRows.map((r) => {
                    const key = rowKey(r);
                    const value = counts[key] ?? "";
                    const diff = /^\d+$/.test(value.trim()) ? parseInt(value, 10) - r.in_labaid : null;
                    return (
                      <tr key={key}>
                        <td data-label="Reagent">{r.antibody}</td>
                        <td data-label="Lot #">{r.lot_number}</td>
                        <td data-label="Expiry">{r.expiration || "—"}</td>
                        <td data-label="Status">{r.status}</td>
                        <td data-label="Cells">{r.cells || "—"}</td>
                        <td data-label="In LabAid">{r.in_labaid}</td>
                        <td data-label="Counted">
                          <input
                            className="stock-count-input"
                            type="number"
                            min={0}
                            inputMode="numeric"
                            aria-label={`Counted for ${r.antibody} lot ${r.lot_number} in ${location}`}
                            value={value}
                            disabled={!canSave}
                            onChange={(e) => setCounts({ ...counts, [key]: e.target.value })}
                          />
                        </td>
                        <td data-label="Difference" className={diff == null || diff === 0 ? "" : diff < 0 ? "stock-count-short" : "stock-count-extra"}>
                          {diff == null ? "" : diff === 0 ? "✓" : diff > 0 ? `+${diff}` : diff}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        ))
      )}

      {canSave && rows.length > 0 && (
        <div className="stock-count-actions">
          <span className="text-muted">
            {entered.length} of {rows.length} row{rows.length === 1 ? "" : "s"} counted
          </span>
          <button type="button" disabled={entered.length === 0} onClick={() => setConfirming(true)}>
            Review and save
          </button>
        </div>
      )}

      {confirming && (
        <Modal onClose={() => setConfirming(false)} ariaLabel="Review count">
          <div className="modal-content">
            <h2>Review count</h2>
            <p>
              {entered.length} row{entered.length === 1 ? "" : "s"} counted
              {rows.length > entered.length && `, ${rows.length - entered.length} left blank and unchanged`}.{" "}
              {changes.length === 0 && "Everything matches LabAid."}
            </p>
            {changes.length > 0 && (
              <>
                <ul className="stock-count-review">
                  {changes.map(({ row, counted }) => {
                    const diff = counted - row.in_labaid;
                    return (
                      <li key={rowKey(row)}>
                        <strong>{row.antibody}</strong>, lot {row.lot_number}, {row.location}
                        <div className="text-muted">
                          LabAid has {row.in_labaid}, counted {counted}:{" "}
                          <span className={diff < 0 ? "stock-count-short" : "stock-count-extra"}>
                            {diff < 0 ? `${-diff} will be marked depleted` : `${diff} will be received`}
                          </span>
                        </div>
                      </li>
                    );
                  })}
                </ul>
                {missing > 0 && <p>{missing} vial{missing === 1 ? "" : "s"} not found will be marked depleted.</p>}
                {extra > 0 && <p>{extra} extra vial{extra === 1 ? "" : "s"} will be received into stock.</p>}
              </>
            )}
            <div className="form-group">
              <label htmlFor="stock-count-note">
                {changes.length > 0 ? "Reason for the differences" : "Note (optional)"}
              </label>
              <input
                id="stock-count-note"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder={changes.length > 0 ? "e.g. Monthly count, missing vials not on the shelf" : "e.g. Monthly count"}
                maxLength={500}
              />
            </div>
            <div className="action-btns">
              <button
                type="button"
                className={changes.length > 0 ? "btn-danger" : undefined}
                onClick={handleSave}
                disabled={saving || (changes.length > 0 && !note.trim())}
              >
                {saving ? "Saving..." : "Save counts"}
              </button>
              <button type="button" className="btn-secondary" onClick={() => setConfirming(false)}>
                Cancel
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
