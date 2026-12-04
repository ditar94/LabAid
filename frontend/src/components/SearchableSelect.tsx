/** Dropdown with a search box, for lists too long to scroll (reagents, supplies, labs). */

import { useState, useRef, useEffect, useCallback } from "react";
import { ChevronDown } from "lucide-react";

interface Option {
  value: string;
  label: string;
}

interface SearchableSelectProps {
  options: Option[];
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  ariaLabel?: string;
  /**
   * Let the user add what they typed when it matches no option. Matching
   * ignores case and extra spaces, so "fridge 2" picks the saved "Fridge 2"
   * instead of offering a near-duplicate.
   */
  allowCreate?: boolean;
  /** Id for the trigger button, so a form label can point at it. */
  id?: string;
}

/** Collapse runs of spaces and trim, the same tidy-up the server applies. */
const tidy = (text: string) => text.trim().replace(/\s+/g, " ");

/**
 * Let the user type to narrow the options and pick one by mouse or keyboard, optionally adding
 * what they typed as a new option.
 */
export default function SearchableSelect({
  options,
  value,
  onChange,
  placeholder = "Search...",
  ariaLabel = "Select option",
  allowCreate = false,
  id,
}: SearchableSelectProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [highlighted, setHighlighted] = useState(0);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const selected = options.find((o) => o.value === value);
  const typed = tidy(query);
  const matches = typed
    ? options.filter((o) => tidy(o.label).toLowerCase().includes(typed.toLowerCase()))
    : options;
  const canCreate = allowCreate && !!typed
    && !options.some((o) => tidy(o.label).toLowerCase() === typed.toLowerCase());
  const filtered = canCreate ? [...matches, { value: typed, label: `Add "${typed}"` }] : matches;

  const close = useCallback(() => {
    setOpen(false);
    setQuery("");
    setHighlighted(0);
  }, []);

  useEffect(() => {
    if (!open) return;
    const handler = (e: MouseEvent) => {
      if (wrapperRef.current && !wrapperRef.current.contains(e.target as Node)) {
        close();
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [open, close]);

  useEffect(() => {
    if (open && inputRef.current) inputRef.current.focus();
  }, [open]);

  useEffect(() => {
    setHighlighted(0);
  }, [query]);

  const handleSelect = (val: string) => {
    onChange(val);
    close();
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      close();
      return;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlighted((h) => Math.min(h + 1, filtered.length - 1));
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlighted((h) => Math.max(h - 1, 0));
      return;
    }
    if (e.key === "Enter" && filtered[highlighted]) {
      e.preventDefault();
      handleSelect(filtered[highlighted].value);
    }
  };

  // Scroll highlighted item into view
  useEffect(() => {
    if (!listRef.current) return;
    const el = listRef.current.children[highlighted] as HTMLElement | undefined;
    el?.scrollIntoView({ block: "nearest" });
  }, [highlighted]);

  return (
    <div className="searchable-select" ref={wrapperRef}>
      <button
        type="button"
        id={id}
        className="searchable-select-trigger"
        onClick={() => setOpen(!open)}
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
      >
        <span>{selected?.label || (allowCreate && value) || placeholder}</span>
        <ChevronDown size={14} />
      </button>

      {open && (
        <div className="searchable-select-dropdown" role="listbox">
          <div className="searchable-select-search">
            <input
              ref={inputRef}
              type="text"
              placeholder={placeholder}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={handleKeyDown}
              aria-label="Filter options"
            />
          </div>
          <div className="searchable-select-options" ref={listRef}>
            {filtered.length === 0 ? (
              <div className="searchable-select-empty">No matches</div>
            ) : (
              filtered.map((opt, i) => (
                <div
                  key={canCreate && i === matches.length ? "__create" : opt.value}
                  className={`searchable-select-option${i === highlighted ? " highlighted" : ""}${opt.value === value ? " selected" : ""}${canCreate && i === matches.length ? " searchable-select-create" : ""}`}
                  role="option"
                  aria-selected={opt.value === value}
                  onClick={() => handleSelect(opt.value)}
                  onMouseEnter={() => setHighlighted(i)}
                >
                  {opt.label}
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
