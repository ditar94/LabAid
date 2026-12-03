/**
 * Small building blocks for long admin lists: a search box, a row of status
 * chips with counts, and a pager. They keep the leads, demo labs, labs and
 * ticket lists usable when they grow to hundreds of rows.
 */
import { useEffect, useState } from "react";
import { Search } from "lucide-react";

export interface FilterChip {
  key: string;
  label: string;
  count: number;
}

/** A search input that reports its value after the user pauses typing. */
export function ListSearch({
  value,
  onChange,
  placeholder,
  label,
  delayMs = 0,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  label: string;
  /** Wait this long before reporting, for searches that call the server. */
  delayMs?: number;
}) {
  // The box keeps its own text and reports it once typing pauses, so a slow
  // server search doesn't fire on every key.
  const [draft, setDraft] = useState(value);

  useEffect(() => {
    if (draft === value) return;
    const timer = window.setTimeout(() => onChange(draft), delayMs);
    return () => window.clearTimeout(timer);
  }, [draft, value, onChange, delayMs]);

  return (
    <div className="list-tools-search">
      <Search size={15} className="list-tools-search-icon" aria-hidden="true" />
      <input
        type="search"
        placeholder={placeholder}
        aria-label={label}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
      />
    </div>
  );
}

/** One chip per status. Chips with no rows are hidden unless selected. */
export function FilterChips({
  chips,
  selected,
  onSelect,
  label,
}: {
  chips: FilterChip[];
  selected: string;
  onSelect: (key: string) => void;
  label: string;
}) {
  return (
    <div className="list-tools-chips" role="group" aria-label={label}>
      {chips
        .filter((c) => c.count > 0 || c.key === selected)
        .map((c) => (
          <button
            key={c.key}
            type="button"
            className={`btn-chip ${selected === c.key ? "btn-chip-primary" : "btn-chip-secondary"}`}
            aria-pressed={selected === c.key}
            onClick={() => onSelect(c.key)}
          >
            {c.label}
            <span className="list-tools-chip-count">{c.count}</span>
          </button>
        ))}
    </div>
  );
}

/** "Showing 51–100 of 312" with previous and next buttons. Hidden when one page holds everything. */
export function Pager({
  offset,
  pageSize,
  total,
  onChange,
}: {
  offset: number;
  pageSize: number;
  total: number;
  onChange: (offset: number) => void;
}) {
  if (total <= pageSize) return null;
  const last = Math.min(offset + pageSize, total);
  return (
    <div className="list-tools-pager">
      <span className="text-muted">
        Showing {offset + 1}–{last} of {total}
      </span>
      <div className="list-tools-pager-btns">
        <button
          type="button"
          className="btn-sm btn-secondary"
          disabled={offset === 0}
          onClick={() => onChange(Math.max(0, offset - pageSize))}
        >
          Previous
        </button>
        <button
          type="button"
          className="btn-sm btn-secondary"
          disabled={last >= total}
          onClick={() => onChange(offset + pageSize)}
        >
          Next
        </button>
      </div>
    </div>
  );
}
