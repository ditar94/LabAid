/**
 * The grid of cells for one storage unit, each showing its vial colored by fluorochrome, with
 * highlighting, selection and per-cell actions.
 */

import { Fragment, useState, useCallback, useEffect, useLayoutEffect, useRef, useMemo } from "react";
import { createPortal } from "react-dom";
import type { ReactNode } from "react";
import type { StorageCell, StorageUnit, Fluorochrome } from "../../api/types";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import { useFluoroMap } from "../../hooks/useFluoroMap";
import { qcBadgeClass, qcLabel } from "../QcBadge";
import { antibodyLabel } from "../../utils/format";
import GridLegend from "./GridLegend";
import CapacityBar from "./CapacityBar";

interface Props {
  rows: number;
  cols: number;
  cells: StorageCell[];
  highlightVialIds: Set<string>;
  highlightNextCellId?: string | null;
  recommendedCellId?: string | null;
  onCellClick?: (cell: StorageCell) => void;
  selectedCellId?: string | null;
  selectedCellIds?: Set<string>;
  /**
   * Controls which cells are clickable and how clicks behave:
   * - "normal": occupied cells with popout expand/collapse (default)
   * - "source": highlighted occupied cells, immediate toggle (no expand)
   * - "destination": empty cells only, immediate action (no expand)
   */
  selectionMode?: "normal" | "source" | "destination";
  fluorochromes?: Fluorochrome[];
  previewCellIds?: Set<string>;
  popoutActions?: (cell: StorageCell) => Array<{
    label: string;
    onClick: () => void;
    variant?: "primary" | "danger" | "default";
  }>;
  unit?: StorageUnit;
  showTempBadge?: boolean;
  legendExtra?: ReactNode;
  hideLegend?: boolean;
  unitOptions?: { id: string; label: string }[];
  onUnitChange?: (unitId: string) => void;
  collapsible?: boolean;
}

/**
 * A fluorochrome's hex color at the given opacity, for tinting a cell; empty when the color
 * can't be read.
 */
function hexToRgba(hex: string, opacity: number): string {
  const h = hex.replace("#", "");
  const r = parseInt(h.substring(0, 2), 16);
  const g = parseInt(h.substring(2, 4), 16);
  const b = parseInt(h.substring(4, 6), 16);
  if (isNaN(r) || isNaN(g) || isNaN(b)) return "";
  return `rgba(${r},${g},${b},${opacity})`;
}

const POPOUT_GAP = 6;
const VIEWPORT_MARGIN = 8;

/**
 * Where to put a vial's detail card, in viewport coordinates.
 *
 * Beside the cell, on whichever side has room, aligned with the cell's top
 * and kept on screen. When neither side fits (a narrow grid in a modal),
 * the card goes below or above the cell instead of covering its neighbours.
 */
function placePopout(
  cell: { top: number; bottom: number; left: number; right: number },
  width: number,
  height: number,
  viewportWidth: number,
  viewportHeight: number,
): { top: number; left: number } {
  const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(v, max));
  const maxLeft = viewportWidth - VIEWPORT_MARGIN - width;
  const maxTop = viewportHeight - VIEWPORT_MARGIN - height;
  const right = cell.right + POPOUT_GAP;
  const left = cell.left - POPOUT_GAP - width;
  if (right <= maxLeft || left >= VIEWPORT_MARGIN) {
    const x = right <= maxLeft ? right : left;
    const top = cell.top + height <= viewportHeight - VIEWPORT_MARGIN ? cell.top : cell.bottom - height;
    return { left: x, top: clamp(top, VIEWPORT_MARGIN, maxTop) };
  }
  const below = cell.bottom + POPOUT_GAP;
  const top = below <= maxTop ? below : cell.top - POPOUT_GAP - height;
  return { left: clamp(cell.left, VIEWPORT_MARGIN, maxLeft), top: clamp(top, VIEWPORT_MARGIN, maxTop) };
}

/**
 * Draw a storage unit's grid. Highlights the vials a scan found and the suggested next cell,
 * supports single and multi-select (for moving), and opens a popout with actions for the
 * clicked vial.
 */
export default function StorageGrid({
  rows,
  cols,
  cells,
  highlightVialIds,
  highlightNextCellId,
  recommendedCellId,
  onCellClick,
  selectedCellId,
  selectedCellIds,
  selectionMode = "normal",
  fluorochromes = [],
  previewCellIds,
  popoutActions,
  unit,
  showTempBadge = true,
  legendExtra,
  hideLegend = false,
  unitOptions,
  onUnitChange,
  collapsible = false,
}: Props) {
  const [expandedCellId, setExpandedCellId] = useState<string | null>(null);
  const [hoveredCellId, setHoveredCellId] = useState<string | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const popoutRef = useRef<HTMLDivElement>(null);

  // Close expanded cell when clicking outside the grid
  useEffect(() => {
    if (!expandedCellId) return;
    const handleClickOutside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (gridRef.current && !gridRef.current.contains(target) && !popoutRef.current?.contains(target)) {
        setExpandedCellId(null);
      }
    };
    document.addEventListener("click", handleClickOutside);
    return () => document.removeEventListener("click", handleClickOutside);
  }, [expandedCellId]);

  // Escape closes the open vial card first. The grid often sits inside a
  // Modal that also closes on Escape, and clicking a cell focuses that
  // modal, so listen in the capture phase and stop the key there: one
  // press closes only the card, the next closes the popup.
  useEffect(() => {
    if (!expandedCellId) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      setExpandedCellId(null);
    };
    document.addEventListener("keydown", handleKeyDown, true);
    return () => document.removeEventListener("keydown", handleKeyDown, true);
  }, [expandedCellId]);

  // Close expanded cell when entering move mode
  useEffect(() => {
    if (selectionMode !== "normal") setExpandedCellId(null);
  }, [selectionMode]);

  const cellMap = useMemo(() => {
    const map = new Map<string, StorageCell>();
    for (const cell of cells) {
      map.set(`${cell.row}-${cell.col}`, cell);
    }
    return map;
  }, [cells]);

  const fluoroMap = useFluoroMap(fluorochromes);

  const isMobile = useMediaQuery("(max-width: 768px)");

  // On desktop the card follows the open vial, or the hovered one when none is open.
  const popoutCellId = isMobile ? expandedCellId : (expandedCellId ?? hoveredCellId);

  // The card is portaled to <body> and placed in viewport coordinates. Rendered
  // inside the cell, it was clipped by the grid's scroll container and modals
  // (a kit's name was cut off on narrow grids) and sat under modal overlays.
  // It is measured and moved directly, before paint, so it never flashes at a stale spot.
  useLayoutEffect(() => {
    if (isMobile || !popoutCellId) return;
    const place = () => {
      const cellEl = gridRef.current?.querySelector(`[data-cell-id="${popoutCellId}"]`);
      const card = popoutRef.current;
      if (!cellEl || !card) return;
      const { top, left } = placePopout(cellEl.getBoundingClientRect(), card.offsetWidth, card.offsetHeight, window.innerWidth, window.innerHeight);
      card.style.top = `${top}px`;
      card.style.left = `${left}px`;
      card.style.visibility = "visible";
    };
    place();
    // Opening a hovered vial adds the close button and actions, so the card
    // grows without changing which cell it belongs to: place it again.
    const resize = new ResizeObserver(place);
    if (popoutRef.current) resize.observe(popoutRef.current);
    // An opened vial's cell scales up over a short transition; placed from its
    // mid-transition size, the card would sit a little off depending on timing.
    const cellEl = gridRef.current?.querySelector(`[data-cell-id="${popoutCellId}"]`);
    cellEl?.addEventListener("transitionend", place);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      resize.disconnect();
      cellEl?.removeEventListener("transitionend", place);
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [isMobile, popoutCellId]);

  const handleCellClick = useCallback(
    (cell: StorageCell, isClickable: boolean) => {
      // In source/destination mode: immediate action, skip expand/popout
      if (selectionMode === "source" || selectionMode === "destination") {
        if (isClickable) onCellClick?.(cell);
        return;
      }

      // "normal" mode
      const hasVial = !!cell.vial_id;

      // On mobile: always toggle expand for occupied cells (no hover state)
      if (isMobile && hasVial && cell.vial) {
        setExpandedCellId(expandedCellId === cell.id ? null : cell.id);
        return;
      }

      // When popoutActions provided: occupied cell taps only toggle popout, never fire onCellClick
      if (hasVial && cell.vial && popoutActions) {
        if (expandedCellId === cell.id) {
          setExpandedCellId(null);
        } else {
          setExpandedCellId(cell.id);
        }
        return;
      }

      // Legacy: first tap expands, second tap collapses + triggers action
      if (hasVial && cell.vial) {
        if (expandedCellId !== cell.id) {
          setExpandedCellId(cell.id);
          return;
        }
        setExpandedCellId(null);
      }

      if (isClickable) onCellClick?.(cell);
    },
    [expandedCellId, onCellClick, selectionMode, popoutActions, isMobile]
  );

  // Collapse expanded cell when clicking outside
  const handleGridClick = useCallback(
    (e: React.MouseEvent) => {
      if (expandedCellId && (e.target as HTMLElement).closest(".grid-cell") === null) {
        setExpandedCellId(null);
      }
    },
    [expandedCellId]
  );

  const gridElement = (
    <div
      ref={gridRef}
      className="storage-grid"
      style={{
        display: "grid",
        gridTemplateColumns: isMobile
          // Capped so a small unit (temporary storage starts at one cell) isn't one giant tile.
          ? `18px repeat(${cols}, minmax(0, 72px))`
          : `24px repeat(${cols}, var(--grid-cell-size, 42px))`,
        gap: "2px",
      }}
      onClick={handleGridClick}
    >
      {/* Header row */}
      <div className="grid-header-corner" />
      {Array.from({ length: cols }, (_, c) => (
        <div key={`h-${c}`} className="grid-header">
          {c + 1}
        </div>
      ))}

      {/* Data rows */}
      {Array.from({ length: rows }, (_, r) => (
        <Fragment key={`row-${r}`}>
          <div className="grid-row-label">
            {String.fromCharCode(65 + r)}
          </div>
          {Array.from({ length: cols }, (_, c) => {
            const cell = cellMap.get(`${r}-${c}`);
            if (!cell)
              return <div key={`${r}-${c}`} className="grid-cell empty" />;

            const hasVial = !!cell.vial_id;
            const isHighlighted = cell.vial_id
              ? highlightVialIds.has(cell.vial_id)
              : false;
            const isSelected = cell.id === selectedCellId || (selectedCellIds?.has(cell.id) ?? false);
            const isNextEmpty = cell.id === highlightNextCellId;
            const isRecommended = cell.id === recommendedCellId;
            const isExpanded = cell.id === expandedCellId;

            const vialInfo = cell.vial;

            // Determine clickability based on selectionMode
            const isClickable =
              selectionMode === "destination" ? !hasVial :
              selectionMode === "source" ? hasVial :
              hasVial; // "normal"

            // When highlighting a specific lot, dim non-relevant occupied cells
            const hasHighlights = highlightVialIds.size > 0;
            const isDimmed = hasHighlights && hasVial && !isHighlighted && !isSelected && !isRecommended;

            let className = "grid-cell";
            if (isSelected) className += " selected";
            else if (isRecommended) className += " recommended";
            else if (isHighlighted) className += " highlighted";
            else if (isNextEmpty) className += " next-empty";
            else if (selectionMode === "destination" && !hasVial) className += " empty-clickable";
            else if (selectionMode === "normal" && hasVial) className += " occupied-clickable";
            else if (hasVial) className += " occupied";

            if (previewCellIds?.has(cell.id)) className += " preview-fill";
            if (isExpanded && hasVial) className += " expanded";
            if (isDimmed) className += " dimmed";

            // Vial status classes
            if (hasVial && vialInfo) {
              if (vialInfo.status === "opened") className += " vial-opened";
            }

            const fluoroColor = vialInfo?.antibody_fluorochrome
              ? fluoroMap.get(vialInfo.antibody_fluorochrome.toLowerCase())
              : undefined;
            const effectiveColor = fluoroColor || (vialInfo?.color ?? undefined);

            const cellStyle: React.CSSProperties = {};
            if (hasVial && effectiveColor) {
              (cellStyle as Record<string, string>)["--fluoro-color"] = effectiveColor;
              (cellStyle as Record<string, string>)["--fluoro-bg"] = hexToRgba(effectiveColor, 0.12);
              (cellStyle as Record<string, string>)["--fluoro-bg-strong"] = hexToRgba(effectiveColor, 0.25);
            }

            return (
              <div
                key={`${r}-${c}`}
                className={className}
                data-cell-id={cell.id}
                onClick={() => handleCellClick(cell, isClickable)}
                onMouseEnter={hasVial && !isMobile ? () => setHoveredCellId(cell.id) : undefined}
                onMouseLeave={hasVial && !isMobile ? () => setHoveredCellId(null) : undefined}
                style={cellStyle}
              >
                {hasVial && vialInfo ? (
                  <>
                    <span
                      className="cell-abbrev"
                      style={effectiveColor ? { color: effectiveColor } : undefined}
                    >
                      {vialInfo.antibody_short_code || vialInfo.antibody_target}
                    </span>
                  </>
                ) : (
                  <span className="cell-label">{cell.label}</span>
                )}
              </div>
            );
          })}
        </Fragment>
      ))}
    </div>
  );

  // Portaled to document.body so no parent's overflow, transform or stacking
  // context can clip or cover it. Phones get a centered card over a backdrop.
  const popoutPortal = (() => {
    if (!popoutCellId) return null;
    const popoutCell = cells.find((c) => c.id === popoutCellId);
    if (!popoutCell?.vial) return null;
    const vi = popoutCell.vial;
    const fc = vi.antibody_fluorochrome
      ? fluoroMap.get(vi.antibody_fluorochrome.toLowerCase())
      : undefined;
    const color = fc || (vi.color ?? undefined);
    const isOpen = popoutCellId === expandedCellId;
    const actions = isOpen && popoutActions ? popoutActions(popoutCell) : [];

    return createPortal(
      <>
        {isMobile && (
          <div
            className="mobile-popout-backdrop"
            onClick={() => setExpandedCellId(null)}
          />
        )}
        <div
          ref={popoutRef}
          className={`cell-popout ${isMobile ? "mobile" : "floating"}${isOpen ? " open" : ""}`}
        >
          {isOpen && (
            <button
              className="popout-close"
              onClick={() => setExpandedCellId(null)}
              aria-label="Close"
            >×</button>
          )}
          <div className="popout-header" style={color ? { color } : undefined}>
            {antibodyLabel({ name: vi.antibody_name, target: vi.antibody_target, fluorochrome: vi.antibody_fluorochrome })}
          </div>
          <div className="popout-row">
            <span className="popout-label">Lot</span>
            <span>{vi.lot_number}</span>
          </div>
          {vi.expiration_date && (
            <div className="popout-row">
              <span className="popout-label">Exp</span>
              <span>{vi.expiration_date}</span>
            </div>
          )}
          <div className="popout-row">
            <span className="popout-label">Status</span>
            <span className={`popout-status popout-status-${vi.status}`}>
              {vi.status}
            </span>
          </div>
          {vi.qc_status && (
            <div className="popout-row">
              <span className="popout-label">QC</span>
              <span className={`badge badge-sm ${qcBadgeClass(vi.qc_status)}`}>
                {qcLabel(vi.qc_status)}
              </span>
            </div>
          )}
          <div className="popout-cell-label">{popoutCell.label}</div>
          {actions.length > 0 && (
            <div className="popout-actions">
              {actions.map((action, i) => (
                <button
                  key={i}
                  className={`popout-action-btn${action.variant === "primary" ? " popout-action-primary" : action.variant === "danger" ? " popout-action-danger" : ""}`}
                  onClick={() => { setExpandedCellId(null); action.onClick(); }}
                >{action.label}</button>
              ))}
            </div>
          )}
        </div>
      </>,
      document.body
    );
  })();

  // Panel mode: wrap grid with header + legend
  if (unit) {
    const totalCells = cells.length;
    const occupiedCount = cells.filter((c) => !!c.vial_id).length;

    const summaryContent = unitOptions && onUnitChange ? (
      <select
        className="sv-unit-summary-select"
        value={unit.id}
        onChange={(e) => onUnitChange(e.target.value)}
        onClick={(e) => e.stopPropagation()}
      >
        <option value="">Select destination...</option>
        {unitOptions.map((o) => (
          <option key={o.id} value={o.id}>{o.label}</option>
        ))}
      </select>
    ) : (
      <span className="sv-unit-summary-name">{unit.name}</span>
    );

    const panelContent = (
      <>
        {gridElement}
        {!hideLegend && (
          <GridLegend>{legendExtra}</GridLegend>
        )}
      </>
    );

    if (collapsible) {
      return (
        <details open className="sv-unit-section" data-unit-id={unit.id}>
          {popoutPortal}
          <summary className="sv-unit-summary">
            {summaryContent}
            <span className="sv-unit-summary-count">{occupiedCount}/{totalCells}</span>
          </summary>
          {panelContent}
        </details>
      );
    }

    return (
      <div className="grid-container">
        {popoutPortal}
        <div className="sv-grid-panel">
          <div className="move-body-header">
            {unitOptions && onUnitChange ? (
              <select
                className="move-body-title-select"
                value={unit.id}
                onChange={(e) => onUnitChange(e.target.value)}
              >
                <option value="">Select destination...</option>
                {unitOptions.map((o) => (
                  <option key={o.id} value={o.id}>{o.label}</option>
                ))}
              </select>
            ) : (
              <span className="move-body-title">
                {unit.name}
                {showTempBadge && unit.is_temporary && (
                  <span className="temp-badge">Auto</span>
                )}
              </span>
            )}
            <div className="move-body-capacity">
              <CapacityBar occupied={occupiedCount} total={totalCells} />
            </div>
          </div>
          {gridElement}
          {!hideLegend && (
            <GridLegend>{legendExtra}</GridLegend>
          )}
        </div>
      </div>
    );
  }

  return <>{popoutPortal}{gridElement}</>;
}
