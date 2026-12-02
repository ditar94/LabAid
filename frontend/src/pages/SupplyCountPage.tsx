import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Supply } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { useToast } from "../context/ToastContext";
import { errorDetail } from "../utils/supplies";
import { formatDate } from "../utils/format";
import { pluralize } from "../utils/stock";

/** One line of the count: a supply, or one lot of an expiry-tracked supply. */
interface CountRow {
  key: string;
  supply: Supply;
  batchId: string | null;
  lot: string;
  expected: number;
}

const NO_LOCATION = "No location set";

/** Same rows and order as the printed count sheet, so techs can type straight from it. */
function buildRows(supplies: Supply[]): Map<string, CountRow[]> {
  const rows: (CountRow & { location: string })[] = [];
  for (const s of supplies) {
    const location = s.location || NO_LOCATION;
    if (s.tracks_expiry && s.batches.length > 0) {
      for (const b of s.batches) {
        const lot = [b.lot_number, b.expiration_date && `exp ${formatDate(b.expiration_date)}`, b.is_expired && "expired"]
          .filter(Boolean).join(" · ");
        rows.push({ key: b.id, supply: s, batchId: b.id, lot, expected: b.quantity, location });
      }
    } else if (!s.tracks_expiry) {
      rows.push({ key: s.id, supply: s, batchId: null, lot: "", expected: s.on_hand, location });
    }
  }
  rows.sort((a, b) =>
    Number(a.location === NO_LOCATION) - Number(b.location === NO_LOCATION)
    || a.location.localeCompare(b.location)
    || a.supply.name.localeCompare(b.supply.name));
  const grouped = new Map<string, CountRow[]>();
  for (const r of rows) grouped.set(r.location, [...(grouped.get(r.location) ?? []), r]);
  return grouped;
}

/**
 * Enter a shelf count. Blank rows are skipped; every filled row is saved,
 * even when it matches, so the item shows when it was last counted.
 */
export default function SupplyCountPage() {
  const { user } = useAuth();
  const { selectedLab } = useSharedData();
  const queryClient = useQueryClient();
  const { addToast } = useToast();
  const navigate = useNavigate();
  const [counts, setCounts] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const { data: supplies = [], isSuccess } = useQuery({
    queryKey: ["supplies", selectedLab, false],
    queryFn: () => api.get<Supply[]>("/supplies/").then((r) => r.data),
    enabled: !!selectedLab,
  });
  const grouped = useMemo(() => buildRows(supplies), [supplies]);
  const allRows = useMemo(() => [...grouped.values()].flat(), [grouped]);
  const entered = allRows.filter((r) => (counts[r.key] ?? "").trim() !== "");
  const changed = entered.filter((r) => parseInt(counts[r.key], 10) !== r.expected);
  const untrackedLots = supplies.filter((s) => s.tracks_expiry && s.batches.length === 0);

  if (user?.role === "read_only") {
    return (
      <div>
        <div className="page-header"><h1>Supply Count</h1></div>
        <p className="page-desc">Read-only users can view supplies but can't record a count. Ask a tech or supervisor to enter it.</p>
        <button type="button" className="btn-chip btn-chip-secondary" onClick={() => navigate("/supplies")}>Back to Supplies</button>
      </div>
    );
  }

  const save = async () => {
    setError(null);
    setSaving(true);
    try {
      await api.post("/supplies/count", {
        entries: entered.map((r) => ({ supply_id: r.supply.id, batch_id: r.batchId, counted: parseInt(counts[r.key], 10) })),
        note: note.trim() || null,
      });
      addToast(
        changed.length
          ? `Count saved. ${changed.length} item${changed.length === 1 ? "" : "s"} corrected.`
          : "Count saved. Everything matched.",
        "success",
      );
      for (const key of ["supplies", "orders"]) queryClient.invalidateQueries({ queryKey: [key] });
      navigate("/supplies");
    } catch (err) {
      setError(errorDetail(err, "Could not save the count"));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>Supply Count</h1>
        <div className="filters">
          <button type="button" className="btn-chip btn-chip-secondary" onClick={() => navigate("/supplies")}>Back to Supplies</button>
        </div>
      </div>
      <p className="page-desc">
        Type what's on the shelf. Leave a row blank to skip it. Saving sets each item to what you counted.
      </p>

      {isSuccess && allRows.length === 0 && <p className="field-hint">No supplies to count yet.</p>}

      {[...grouped.entries()].map(([location, rows]) => (
        <section key={location} className="supply-count-group">
          <h3 className="supply-detail-heading">{location}</h3>
          <table className="supply-table supply-count-table">
            <colgroup>
              <col className="supply-count-col-item" />
              <col className="supply-count-col-lot" />
              <col className="supply-count-col-num" />
              <col className="supply-count-col-num" />
              <col className="supply-count-col-num" />
            </colgroup>
            <thead>
              <tr><th>Item</th><th>Lot / Expiry</th><th>In LabAid</th><th>Counted</th><th>Change</th></tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const raw = (counts[r.key] ?? "").trim();
                const diff = raw === "" ? null : parseInt(raw, 10) - r.expected;
                return (
                  <tr key={r.key}>
                    <td>
                      {r.supply.name}
                      {r.supply.catalog_number && <div className="supply-table-note">Cat # {r.supply.catalog_number}</div>}
                    </td>
                    <td>{r.lot || "—"}</td>
                    <td>{r.expected} {pluralize(r.supply.unit_name, r.expected)}</td>
                    <td>
                      <input
                        type="number"
                        min={0}
                        inputMode="numeric"
                        className="supply-count-input"
                        aria-label={`Counted ${r.supply.name}${r.lot ? ` ${r.lot}` : ""}`}
                        value={counts[r.key] ?? ""}
                        onChange={(e) => setCounts((c) => ({ ...c, [r.key]: e.target.value }))}
                      />
                    </td>
                    <td className={diff == null || diff === 0 ? "supply-count-same" : diff < 0 ? "supply-count-short" : "supply-count-over"}>
                      {diff == null ? "" : diff === 0 ? "matches" : diff > 0 ? `+${diff}` : diff}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </section>
      ))}

      {untrackedLots.length > 0 && (
        <p className="field-hint">
          {untrackedLots.map((s) => s.name).join(", ")} track lots and have none on record. Use Receive to add a lot with its expiry.
        </p>
      )}

      {allRows.length > 0 && (
        <div className="supply-count-footer">
          <div className="form-group">
            <label htmlFor="count-note">Note (optional)</label>
            <input id="count-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Monthly count" />
          </div>
          {error && <p className="error">{error}</p>}
          <div className="action-btns">
            <button type="button" onClick={save} disabled={saving || entered.length === 0}>
              {saving ? "Saving..." : `Save counts${entered.length ? ` (${entered.length})` : ""}`}
            </button>
            <span className="field-hint">{changed.length} of {entered.length} entered differ from LabAid</span>
          </div>
        </div>
      )}
    </div>
  );
}
