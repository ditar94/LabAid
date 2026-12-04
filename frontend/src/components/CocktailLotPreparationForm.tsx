/**
 * Form for recording a newly prepared cocktail batch: lot number, preparation and expiry
 * dates, test count, and the reagent lot used for each component.
 */

import { useEffect, useMemo, useState, type FormEvent } from "react";
import api from "../api/client";
import type { CocktailRecipe, Lot } from "../api/types";
import { Modal } from "./Modal";
import { todayISO } from "../utils/format";

interface SourceSelection {
  component_id: string;
  antibody_id: string | null;
  source_lot_id: string;
}

interface Props {
  recipe: CocktailRecipe;
  onSubmit: (values: {
    recipe_id: string;
    lot_number: string;
    preparation_date: string;
    expiration_date: string;
    test_count?: number;
    sources: { component_id: string; source_lot_id: string }[];
  }) => Promise<void>;
  onCancel: () => void;
  loading?: boolean;
}


/**
 * Add days to a YYYY-MM-DD date in local time, for the default expiry (preparation date plus
 * the recipe's shelf life).
 */
function addDays(dateStr: string, days: number): string {
  const d = new Date(dateStr + "T00:00:00");
  d.setDate(d.getDate() + days);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/**
 * The batch form. Expiry defaults to the shelf life from preparation and can be changed by
 * hand; the server refuses one later than the earliest-expiring source lot, since a mix
 * can't outlast its ingredients.
 */
export function CocktailLotPreparationForm({ recipe, onSubmit, onCancel, loading = false }: Props) {
  const [lotNumber, setLotNumber] = useState("");
  const [testCount, setTestCount] = useState("");
  const [preparationDate, setPreparationDate] = useState(todayISO());
  const [expirationDate, setExpirationDate] = useState(addDays(todayISO(), recipe.shelf_life_days));
  const [expirationOverridden, setExpirationOverridden] = useState(false);
  const [sources, setSources] = useState<SourceSelection[]>(
    recipe.components
      .filter((c) => c.antibody_id)
      .map((c) => ({
        component_id: c.id,
        antibody_id: c.antibody_id,
        source_lot_id: "",
      }))
  );
  const [lotsPerAntibody, setLotsPerAntibody] = useState<Map<string, Lot[]>>(new Map());
  const [lotsLoading, setLotsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Compute unique antibody IDs to fetch lots for (skip free text components)
  const uniqueAntibodyIds = useMemo(
    () => [...new Set(recipe.components.filter((c) => c.antibody_id).map((c) => c.antibody_id as string))],
    [recipe.components]
  );

  // Fetch lots for each antibody
  useEffect(() => {
    let cancelled = false;
    setLotsLoading(true);

    Promise.all(
      uniqueAntibodyIds.map((abId) =>
        api.get<Lot[]>("/lots/", { params: { antibody_id: abId } }).then((r) => ({
          antibodyId: abId,
          lots: r.data,
        }))
      )
    )
      .then((results) => {
        if (cancelled) return;
        const map = new Map<string, Lot[]>();
        for (const { antibodyId, lots } of results) {
          map.set(antibodyId, lots);
        }
        setLotsPerAntibody(map);
      })
      .catch(() => {
        if (!cancelled) setError("Failed to load available lots.");
      })
      .finally(() => {
        if (!cancelled) setLotsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [uniqueAntibodyIds]);

  // A mix can't outlast its ingredients: the earliest-expiring selected source lot caps the expiry.
  const earliestSource = useMemo(() => {
    const selected = sources
      .map((s) => (lotsPerAntibody.get(s.antibody_id as string) || []).find((l) => l.id === s.source_lot_id))
      .filter((l): l is Lot => !!l?.expiration_date);
    return selected.reduce<Lot | null>(
      (min, l) => (!min || l.expiration_date! < min.expiration_date! ? l : min),
      null,
    );
  }, [sources, lotsPerAntibody]);

  const shelfLifeExpiration = preparationDate ? addDays(preparationDate, recipe.shelf_life_days) : "";
  const cappedBySource =
    !!earliestSource && !!shelfLifeExpiration && earliestSource.expiration_date! < shelfLifeExpiration;
  const defaultExpiration = cappedBySource ? earliestSource!.expiration_date! : shelfLifeExpiration;

  // Auto-calculate expiration from the preparation date and sources (unless user overrode it)
  useEffect(() => {
    if (!expirationOverridden && defaultExpiration) {
      setExpirationDate(defaultExpiration);
    }
  }, [defaultExpiration, expirationOverridden]);

  const handleExpirationChange = (value: string) => {
    setExpirationDate(value);
    setExpirationOverridden(true);
  };

  const handleSourceChange = (componentId: string, sourceLotId: string) => {
    setSources((prev) =>
      prev.map((s) => (s.component_id === componentId ? { ...s, source_lot_id: sourceLotId } : s))
    );
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    if (!lotNumber.trim()) {
      setError("Lot number is required.");
      return;
    }
    if (!preparationDate) {
      setError("Preparation date is required.");
      return;
    }
    if (!expirationDate) {
      setError("Expiration date is required.");
      return;
    }

    const missingSources = sources.filter((s) => !s.source_lot_id);
    if (missingSources.length > 0) {
      setError("All antibody components must have a source lot selected.");
      return;
    }

    try {
      await onSubmit({
        recipe_id: recipe.id,
        lot_number: lotNumber.trim(),
        preparation_date: preparationDate,
        expiration_date: expirationDate,
        ...(testCount ? { test_count: parseInt(testCount, 10) } : {}),
        sources: sources.map((s) => ({
          component_id: s.component_id,
          source_lot_id: s.source_lot_id,
        })),
      });
    } catch (err: any) {
      setError(err.response?.data?.detail || err.message || "Failed to prepare lot.");
    }
  };

  const formatLotOption = (lot: Lot, badge?: "Current" | "New"): string => {
    const parts: string[] = [lot.lot_number];
    if (lot.expiration_date) {
      parts.push(`exp ${new Date(lot.expiration_date + "T00:00:00").toLocaleDateString()}`);
    }
    const counts = lot.vial_counts;
    if (counts) {
      parts.push(`${counts.sealed}S / ${counts.opened}O`);
    }
    if (lot.qc_status === "approved") {
      parts.push("QC OK");
    } else if (lot.qc_status === "pending") {
      parts.push("QC Pending");
    } else if (lot.qc_status === "failed") {
      parts.push("QC Failed");
    }
    if (badge) {
      parts.push(badge);
    }
    return parts.join(" | ");
  };

  /** Compute FEFO badge for a list of available lots: if 2+ eligible, first = Current, rest = New */
  const computeLotBadge = (lots: Lot[], lotId: string): "Current" | "New" | undefined => {
    if (lots.length < 2) return undefined;
    const sorted = [...lots].sort((a, b) => {
      if (!a.expiration_date && !b.expiration_date) return 0;
      if (!a.expiration_date) return 1;
      if (!b.expiration_date) return -1;
      return new Date(a.expiration_date + "T00:00:00").getTime() - new Date(b.expiration_date + "T00:00:00").getTime();
    });
    if (sorted[0].id === lotId) return "Current";
    return "New";
  };

  return (
    <Modal onClose={onCancel} ariaLabel={`Prepare lot for ${recipe.name}`}>
      <div className="modal-content cf-modal" style={{ maxWidth: 500 }}>
        <h2>Prepare Lot</h2>
        <form
          onSubmit={handleSubmit}
          style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}
        >
          <div className="form-group">
            <label>Lot Number</label>
            <input
              value={lotNumber}
              onChange={(e) => setLotNumber(e.target.value)}
              placeholder="e.g. CKT-2026-001"
              required
            />
          </div>

          <div className="form-group">
            <label>Number of Tests (optional)</label>
            <input
              type="number"
              min="1"
              value={testCount}
              onChange={(e) => setTestCount(e.target.value)}
              placeholder="e.g. 50"
            />
          </div>

          <div style={{ display: "flex", gap: "0.75rem" }}>
            <div className="form-group" style={{ flex: 1 }}>
              <label>Preparation Date</label>
              <input
                type="date"
                value={preparationDate}
                onChange={(e) => setPreparationDate(e.target.value)}
                required
              />
            </div>
            <div className="form-group" style={{ flex: 1 }}>
              <label>
                Expiration Date
                {expirationOverridden && (
                  <button
                    type="button"
                    className="btn-sm btn-secondary"
                    onClick={() => {
                      setExpirationOverridden(false);
                      setExpirationDate(defaultExpiration);
                    }}
                    style={{ marginLeft: "0.5rem", fontSize: "0.75rem" }}
                  >
                    Reset
                  </button>
                )}
              </label>
              <input
                type="date"
                value={expirationDate}
                onChange={(e) => handleExpirationChange(e.target.value)}
                max={earliestSource?.expiration_date ?? undefined}
                required
              />
              {cappedBySource && !expirationOverridden && (
                <p className="page-desc" style={{ fontSize: "0.75rem", margin: "0.25rem 0 0" }}>
                  Set to the expiry of source lot {earliestSource!.lot_number}, which expires before the shelf life ends.
                </p>
              )}
            </div>
          </div>

          <div className="form-group">
            <label>Source Lots</label>
            {lotsLoading && <p className="page-desc">Loading available lots...</p>}
            <div style={{ display: "flex", flexDirection: "column", gap: "0.5rem" }}>
              {recipe.components.map((comp) => {
                const isFreeText = !comp.antibody_id && !!comp.free_text_name;
                const label = isFreeText
                  ? comp.free_text_name!
                  : [comp.antibody_target, comp.antibody_fluorochrome]
                      .filter(Boolean)
                      .join(" - ") || "Unknown antibody";
                const availableLots = isFreeText
                  ? []
                  : (lotsPerAntibody.get(comp.antibody_id!) || []).filter(
                      (l) =>
                        !l.is_archived &&
                        l.qc_status !== "failed" &&
                        (l.vial_counts?.sealed ?? 0) > 0 &&
                        !(l.expiration_date && preparationDate && l.expiration_date < preparationDate)
                    );
                const sourceEntry = sources.find((s) => s.component_id === comp.id);

                return (
                  <div
                    key={comp.id}
                    style={{
                      position: "relative",
                      display: "flex",
                      flexDirection: "column",
                      gap: "0.3rem",
                      padding: "0.4rem 0.5rem",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-sm)",
                    }}
                  >
                    {comp.volume_ul != null && (
                      <span style={{
                        position: "absolute",
                        top: "0.25rem",
                        right: "0.4rem",
                        fontSize: "0.6rem",
                        color: "var(--text-muted)",
                      }}>
                        {comp.volume_ul} uL
                        {testCount && parseInt(testCount, 10) > 0 && (
                          <span> ({(comp.volume_ul * parseInt(testCount, 10)).toLocaleString()} total)</span>
                        )}
                      </span>
                    )}
                    <span style={{ fontSize: "0.75rem", fontWeight: 500, display: "flex", alignItems: "center", gap: "0.35rem" }}>
                      <span style={{ minWidth: "1.2rem", textAlign: "center", fontWeight: 600, color: "var(--text-secondary)", fontSize: "0.65rem" }}>
                        {comp.ordinal}
                      </span>
                      {isFreeText ? <em>{label}</em> : label}
                    </span>
                    {isFreeText ? (
                      <span style={{ fontSize: "0.65rem", color: "var(--text-muted)", fontStyle: "italic", paddingLeft: "1.55rem" }}>
                        No source lot needed
                      </span>
                    ) : (
                      <select
                        value={sourceEntry?.source_lot_id || ""}
                        onChange={(e) => handleSourceChange(comp.id, e.target.value)}
                        required
                      >
                        <option value="">Select lot...</option>
                        {availableLots.map((lot) => (
                          <option key={lot.id} value={lot.id}>
                            {formatLotOption(lot, computeLotBadge(availableLots, lot.id))}
                          </option>
                        ))}
                        {availableLots.length === 0 && !lotsLoading && (
                          <option value="" disabled>
                            No lots available
                          </option>
                        )}
                      </select>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {error && <p className="error">{error}</p>}

          <div className="action-btns" style={{ justifyContent: "center", marginTop: "var(--space-md)" }}>
            <button type="button" className="btn-secondary" onClick={onCancel}>
              Cancel
            </button>
            <button type="submit" disabled={loading || lotsLoading}>
              {loading ? "Preparing..." : "+ New Lot"}
            </button>
          </div>
        </form>
      </div>
    </Modal>
  );
}
