// ── AntibodyCard — Reusable antibody display card ──────────────────────────
// Renders a single antibody as a card matching the InventoryPage design.
// Each page provides its own expanded content via children and configures behavior via props.
//
// Layout:
//   Header  → fluoro circle, name, subtitle, designation badge, active toggle
//   Meta    → lot count, inventory alert badges
//   Submeta → vendor, catalog #
//   Stock   → usable sealed vials against the reorder level (InventoryPage)
//   Counts  → sealed, opened, depleted, total
//   Content → children rendered when expanded (lot tables, drilldowns, etc.)

import { memo, type ReactNode } from "react";
import type { Antibody } from "../api/types";
import InventoryCardBase from "./InventoryCardBase";
import CopyButton from "./CopyButton";
import StockSummary from "./StockSummary";

/** Default fallback color for fluorochrome circles when no color is set. */
const DEFAULT_FLUORO_COLOR = "#9ca3af";

/** Props for a single inventory badge (Reorder, Needs QC, Expiring, etc.). */
export interface AntibodyBadge {
  label: string;
  /** Tooltip explaining the badge. */
  title?: string;
  color: "red" | "yellow" | string;
}

interface AntibodyCardProps {
  /** The antibody data to display. */
  antibody: Antibody;
  /** Aggregate vial counts for this antibody across active lots. */
  counts: { lots: number; sealed: number; opened: number; depleted: number; total: number };
  /** Inventory alert badges (Reorder, Needs QC, Expiring, etc.). */
  badges?: AntibodyBadge[];
  /** Usable sealed vials; when given, the card shows them against the reorder level. */
  usableSealed?: number;
  /** Resolved color for this antibody's fluorochrome (or IVD color). */
  fluoroColor?: string;
  /** If true, hide opened/depleted columns (lab's sealed_counts_only setting). */
  sealedOnly?: boolean;
  /** If true, card is in expanded state (shows children, full-width). */
  expanded?: boolean;
  /** If true, card is transitioning from expanded to collapsed. */
  collapsing?: boolean;
  /** If true, card has a selected visual state (for search pages). */
  selected?: boolean;
  /** Click handler for the card. */
  onClick?: () => void;
  /** Content rendered inside the card when expanded (lot tables, drilldowns, etc.). */
  children?: ReactNode;
  /** Inline styles for the outer div (e.g., grid positioning). */
  style?: React.CSSProperties;
  /** data-antibody-id attribute for scroll targeting. */
  dataAntibodyId?: string;

  // ── InventoryPage-specific props ──────────────────────────────────

  /** Show the active/inactive toggle switch. */
  showActiveToggle?: boolean;
  /** Callback when user clicks the active toggle. */
  onToggleActive?: () => void;
  /** Allow editing the fluorochrome color via color picker overlay. */
  canEditColor?: boolean;
  /** Callback when user changes the fluorochrome color. */
  onColorChange?: (newColor: string) => void;
}

/**
 * Reusable antibody display card.
 *
 * Renders the antibody's visual identity: color circle, name, designation
 * badge, vendor/catalog info, vial counts, and inventory alert badges.
 * Supports three interaction modes:
 *   - Expandable: click toggles expanded state with children
 *   - Selectable: click highlights the card
 *   - Read-only: no click handler
 */
export default memo(function AntibodyCard({
  antibody,
  counts,
  badges,
  usableSealed,
  fluoroColor,
  sealedOnly = false,
  expanded = false,
  collapsing = false,
  selected = false,
  onClick,
  children,
  style,
  dataAntibodyId,
  showActiveToggle = false,
  onToggleActive,
  canEditColor = false,
  onColorChange,
}: AntibodyCardProps) {
  // Resolve the display color: fluorochrome color → IVD color → default gray
  const displayColor = fluoroColor || antibody.color || DEFAULT_FLUORO_COLOR;

  // Two-tier title: large primary word + smaller detail line
  let titleMain: string;
  let titleDetail: string | null;

  if (antibody.name) {
    const spaceIdx = antibody.name.indexOf(" ");
    if (spaceIdx > 0) {
      titleMain = antibody.name.substring(0, spaceIdx);
      titleDetail = antibody.name.substring(spaceIdx + 1);
    } else {
      titleMain = antibody.name;
      titleDetail = antibody.target && antibody.fluorochrome
        ? `${antibody.target}-${antibody.fluorochrome}` : null;
    }
  } else if (antibody.target) {
    titleMain = antibody.target;
    titleDetail = antibody.fluorochrome || null;
  } else {
    titleMain = "Unnamed";
    titleDetail = null;
  }

  return (
    <InventoryCardBase
      expanded={expanded}
      collapsing={collapsing}
      selected={selected}
      onClick={onClick}
      style={style}
      dataId={dataAntibodyId}
      dataIdName="antibody-id"
      expandedContent={children}
    >
      {/* ── Card Header: color circle, name, designation badge, active toggle ── */}
      <div className="inventory-card-header">
        <div className="inventory-title">
          {/* Fluorochrome / IVD color circle with optional color picker */}
          <div
            className={`fluoro-circle${canEditColor && antibody.fluorochrome ? " editable" : ""}`}
            style={{ backgroundColor: displayColor }}
            title={canEditColor && antibody.fluorochrome ? "Click to change color" : undefined}
          >
            {canEditColor && antibody.fluorochrome && (
              <>
                <span className="fluoro-circle-icon">&#x270E;</span>
                <input
                  type="color"
                  className="fluoro-circle-input"
                  value={fluoroColor || DEFAULT_FLUORO_COLOR}
                  onClick={(e) => e.stopPropagation()}
                  onChange={(e) => {
                    e.stopPropagation();
                    onColorChange?.(e.target.value);
                  }}
                />
              </>
            )}
          </div>

          {/* Antibody name: large primary + smaller detail */}
          <span className="inventory-title-text">
            <span className="inventory-title-main">{titleMain}</span>
            {titleDetail && (
              <span className="inventory-title-detail">{titleDetail}</span>
            )}
          </span>

          {/* Designation badge (IVD / RUO / ASR) */}
          <span
            className={`badge badge-designation-${antibody.designation}`}
            style={{ fontSize: "0.7em", marginLeft: 6 }}
          >
            {antibody.designation.toUpperCase()}
          </span>
        </div>

        {/* Active/inactive toggle switch (InventoryPage only) */}
        {showActiveToggle && (
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <div
              className="active-switch"
              onClick={(e) => {
                e.stopPropagation();
                onToggleActive?.();
              }}
              title="Set this antibody as inactive"
            >
              <span className="active-switch-label on">Active</span>
              <div className="active-switch-track on">
                <div className="active-switch-thumb" />
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── Kit markers (IVD multi-color kits) ── */}
      {antibody.components?.length > 0 && (
        <div className="inventory-vendor kit-marker-summary">
          <span>{antibody.components.map((c) => `${c.target} ${c.fluorochrome}`).join(" · ")}</span>
        </div>
      )}
      {/* ── Clone ── */}
      {antibody.clone && (
        <div className="inventory-vendor" style={{ marginBottom: -2 }}>
          <span style={{ fontSize: "0.8em" }}>Clone: {antibody.clone}</span>
        </div>
      )}
      {/* ── Vendor + lot count ── */}
      <div className="inventory-vendor">
        <span>{antibody.vendor || ""}</span>
        <span style={{ fontSize: "0.75em", padding: "2px 10px", border: "1px solid var(--border-light)", borderRadius: "999px", color: "var(--text-muted)" }}>{counts.lots} lot{counts.lots === 1 ? "" : "s"}</span>
      </div>
      {/* ── Catalog number ── */}
      {antibody.catalog_number && (
        <div className="inventory-vendor" style={{ marginTop: -2 }}>
          <span style={{ fontSize: "0.8em" }}>
            Catalog #: {antibody.catalog_number} <CopyButton value={antibody.catalog_number} />
          </span>
        </div>
      )}

      {/* ── Alert badges ── */}
      {badges && badges.length > 0 && (
        <div className="inventory-meta">
          {badges.map((b, i) => (
            <span
              key={i}
              className={`badge badge-${b.color}`}
              style={{ fontSize: "0.75em" }}
              title={b.title}
            >
              {b.label}
            </span>
          ))}
        </div>
      )}

      {usableSealed !== undefined && (
        <StockSummary
          count={usableSealed}
          unit="vial"
          reorderAt={antibody.low_stock_threshold}
          maxAt={antibody.max_stock}
          detail={counts.sealed > usableSealed ? `${counts.sealed - usableSealed} more expired or failed QC` : null}
        />
      )}

      {/* ── Vial count columns ── */}
      <div className="inventory-counts">
        <div>
          <div className="count-label">Sealed</div>
          <div className="count-value">{counts.sealed}</div>
        </div>
        {!sealedOnly && (
          <div>
            <div className="count-label">Opened</div>
            <div className="count-value">{counts.opened}</div>
          </div>
        )}
        {!sealedOnly && (
          <div>
            <div className="count-label">Depleted</div>
            <div className="count-value">{counts.depleted}</div>
          </div>
        )}
        <div>
          <div className="count-label">Total</div>
          <div className="count-value">{counts.total}</div>
        </div>
      </div>
    </InventoryCardBase>
  );
})
