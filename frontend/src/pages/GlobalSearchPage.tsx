/** Super admin search across every lab, for finding a customer's lab, reagent or lot when they ask for help. */

import { useState, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import api from "../api/client";
import type { GlobalSearchResult } from "../api/types";
import { Search, Building2, FlaskConical, TestTubes } from "lucide-react";
import CopyButton from "../components/CopyButton";
import { useAuth } from "../context/AuthContext";
import { useToast } from "../context/ToastContext";
import { qcBadgeClass } from "../components/QcBadge";
import { antibodyLabel } from "../utils/format";

/**
 * Search as the user types (debounced, cancelling the previous request) and let the super
 * admin open the matching lab in support mode.
 */
export default function GlobalSearchPage() {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<GlobalSearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);
  const debounceRef = useRef<ReturnType<typeof setTimeout>>(undefined);
  const { startImpersonation } = useAuth();
  const { addToast } = useToast();
  const navigate = useNavigate();

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (!query.trim()) {
      setResults(null);
      setSearched(false);
      return;
    }
    const controller = new AbortController();
    debounceRef.current = setTimeout(async () => {
      setLoading(true);
      try {
        const res = await api.get<GlobalSearchResult>("/search/global", {
          params: { q: query.trim() },
          signal: controller.signal,
        });
        setResults(res.data);
        setSearched(true);
      } catch (err) {
        if (!controller.signal.aborted) setResults(null);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 300);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
      controller.abort();
    };
  }, [query]);

  const handleEnterLab = async (labId: string, path = "/") => {
    try {
      await startImpersonation(labId);
      navigate(path);
    } catch (err: any) {
      addToast(err.response?.data?.detail || "Cannot enter lab", "danger");
    }
  };

  const totalResults =
    results
      ? results.labs.length + results.antibodies.length + results.lots.length
      : 0;

  return (
    <div>
      <div className="page-header">
        <h1>Global Search</h1>
      </div>
      <p className="page-desc">
        Search across all labs for labs, reagents, and lots.
      </p>

      <div className="guide-search-wrapper" style={{ maxWidth: 600 }}>
        <Search size={16} className="guide-search-icon" />
        <input
          type="text"
          className="guide-search"
          placeholder="Search by lab name, reagent, lot number, catalog #..."
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          autoFocus
        />
      </div>

      {!loading && searched && totalResults === 0 && (
        <div className="empty-state">
          <Search size={40} strokeWidth={1.5} />
          <h3>No results found</h3>
          <p>Try a different search term.</p>
        </div>
      )}

      {results && results.labs.length > 0 && (
        <div style={{ marginBottom: "var(--space-xl)" }}>
          <h3 className="section-heading">
            <Building2 size={16} style={{ marginRight: 6, verticalAlign: -2 }} />
            Labs ({results.labs.length})
          </h3>
          <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Name</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {results.labs.map((lab) => (
                <tr key={lab.id}>
                  <td data-label="Name">{lab.name}</td>
                  <td data-label="Status">
                    <span className={`badge ${lab.is_active ? "badge-success" : "badge-danger"}`}>
                      {lab.is_active ? "Active" : "Suspended"}
                    </span>
                  </td>
                  <td className="action-btns" data-label="Actions">
                    <button
                      className="btn-sm"
                      onClick={() => handleEnterLab(lab.id)}
                    >
                      Enter Lab
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}

      {results && results.antibodies.length > 0 && (
        <div style={{ marginBottom: "var(--space-xl)" }}>
          <h3 className="section-heading">
            <FlaskConical size={16} style={{ marginRight: 6, verticalAlign: -2 }} />
            Reagents ({results.antibodies.length})
          </h3>
          <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Target</th>
                <th>Fluorochrome</th>
                <th>Designation</th>
                <th>Clone</th>
                <th>Catalog #</th>
                <th>Lab</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {results.antibodies.map((ab) => (
                <tr key={ab.id}>
                  <td data-label="Target">
                    {ab.name || ab.target || "—"}
                    {ab.components && ab.components.length > 0 && (
                      <span className="component-list">Contains: {ab.components.map(c => `${c.target}-${c.fluorochrome}`).join(", ")}</span>
                    )}
                  </td>
                  <td data-label="Fluorochrome">{ab.fluorochrome || "—"}</td>
                  <td data-label="Designation"><span className={`badge badge-designation-${ab.designation}`}>{ab.designation.toUpperCase()}</span></td>
                  <td data-label="Clone">{ab.clone || "—"}</td>
                  <td data-label="Catalog #" style={{ fontFamily: "var(--font-mono)" }}>{ab.catalog_number ? <>{ab.catalog_number} <CopyButton value={ab.catalog_number} /></> : "—"}</td>
                  <td data-label="Lab">
                    <span className="badge badge-info">{ab.lab_name}</span>
                  </td>
                  <td className="action-btns" data-label="Actions">
                    <button
                      className="btn-sm"
                      onClick={() => handleEnterLab(ab.lab_id, "/inventory")}
                    >
                      View in Lab
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}

      {results && results.lots.length > 0 && (
        <div style={{ marginBottom: "var(--space-xl)" }}>
          <h3 className="section-heading">
            <TestTubes size={16} style={{ marginRight: 6, verticalAlign: -2 }} />
            Lots ({results.lots.length})
          </h3>
          <div className="table-scroll mobile-cards">
          <table>
            <thead>
              <tr>
                <th>Lot #</th>
                <th>Reagent</th>
                <th>QC Status</th>
                <th>Lab</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {results.lots.map((lot) => (
                <tr key={lot.id}>
                  <td data-label="Lot #" style={{ fontFamily: "var(--font-mono)" }}>{lot.lot_number}</td>
                  <td data-label="Reagent">
                    {antibodyLabel({
                      name: lot.antibody_name,
                      target: lot.antibody_target,
                      fluorochrome: lot.antibody_fluorochrome,
                    })}
                  </td>
                  <td data-label="QC Status">
                    <span className={`badge ${qcBadgeClass(lot.qc_status)}`}>
                      {lot.qc_status}
                    </span>
                  </td>
                  <td data-label="Lab">
                    <span className="badge badge-info">{lot.lab_name}</span>
                  </td>
                  <td className="action-btns" data-label="Actions">
                    <button
                      className="btn-sm"
                      onClick={() => handleEnterLab(lot.lab_id, "/inventory")}
                    >
                      View in Lab
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </div>
      )}
    </div>
  );
}
