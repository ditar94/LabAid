/** Fluorochromes page: the lab's list of fluorochromes and the colour each one shows as across the app. */

import { useState, type FormEvent } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import api from "../api/client";
import type { Fluorochrome } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { useSharedData } from "../context/SharedDataContext";
import { Palette } from "lucide-react";
import EmptyState from "../components/EmptyState";
import { useToast } from "../context/ToastContext";

const DEFAULT_FLUORO_COLOR = "#9ca3af";

/** List the lab's fluorochromes and let supervisors and admins add one or change its colour. */
export default function FluorochromesPage() {
  const { user } = useAuth();
  const { labs, selectedLab, setSelectedLab, refreshFluorochromes } = useSharedData();
  const queryClient = useQueryClient();
  const labParams = user?.role === "super_admin" && selectedLab ? { lab_id: selectedLab } : {};
  // The page isn't in the menu for techs and read-only users, but can still be
  // opened by URL; the API only lets supervisors and admins change it.
  const canEdit = user?.role === "super_admin" || user?.role === "lab_admin" || user?.role === "supervisor";
  const { data: fluorochromes = [], isLoading: loading } = useQuery<Fluorochrome[]>({
    queryKey: ["fluorochromes", selectedLab],
    queryFn: () => api.get("/fluorochromes/", { params: labParams }).then(r => r.data),
    enabled: !!selectedLab,
  });
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({
    name: "",
    color: DEFAULT_FLUORO_COLOR,
  });
  const [error, setError] = useState<string | null>(null);
  const { addToast } = useToast();

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const params: Record<string, string> = {};
    if (user?.role === "super_admin" && selectedLab) {
      params.lab_id = selectedLab;
    }
    try {
      await api.post("/fluorochromes/", form, { params });
      addToast(`Fluorochrome "${form.name}" created`, "success");
      setForm({ name: "", color: DEFAULT_FLUORO_COLOR });
      setShowForm(false);
      queryClient.invalidateQueries({ queryKey: ["fluorochromes"] });
      refreshFluorochromes();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to create fluorochrome");
    }
  };


  const handleColorChange = async (fluoro: Fluorochrome, color: string) => {
    try {
      await api.patch(`/fluorochromes/${fluoro.id}`, { color });
      queryClient.invalidateQueries({ queryKey: ["fluorochromes"] });
      refreshFluorochromes();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to update color");
    }
  };

  return (
    <div>
      <div className="page-header">
        <h1>Fluorochromes</h1>
        <div className="filters">
        {user?.role === "super_admin" && labs.length > 0 && (
            <select
              aria-label="Select lab"
              value={selectedLab}
              onChange={(e) => setSelectedLab(e.target.value)}
            >
              {labs.map((lab) => (
                <option key={lab.id} value={lab.id}>
                  {lab.name}
                </option>
              ))}
            </select>
          )}
        {canEdit && (
          <button className="btn-chip btn-chip-primary" onClick={() => setShowForm(!showForm)}>
            {showForm ? "Cancel" : "+ New Fluorochrome"}
          </button>
        )}
        </div>
      </div>

      {error && <p className="error">{error}</p>}

      {showForm && (
        <form className="inline-form" onSubmit={handleSubmit}>
          <input
            aria-label="Fluorochrome name"
            placeholder="Fluorochrome Name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            required
          />
          <input
            type="color"
            aria-label="Fluorochrome color"
            value={form.color}
            onChange={(e) => setForm({ ...form, color: e.target.value })}
            required
          />
          <button type="submit">Create</button>
        </form>
      )}

      {!loading && fluorochromes.length === 0 ? (
        <EmptyState
          icon={Palette}
          title="No fluorochromes defined"
          description="Add fluorochromes to color-code your storage grid cells."
        />
      ) : (
        <table>
          <thead>
            <tr>
              <th>Name</th>
              <th>Color</th>
            </tr>
          </thead>
          <tbody>
            {fluorochromes.map((f) => (
              <tr key={f.id}>
                <td>{f.name}</td>
                <td>
                  <input
                    type="color"
                    value={f.color}
                    onChange={(e) => handleColorChange(f, e.target.value)}
                    disabled={!canEdit}
                    title={f.color}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
