/** Key under a storage grid explaining what each cell colour means. */

import type { ReactNode } from "react";

interface GridLegendProps {
  children?: ReactNode;
}

/**
 * Show sealed, opened and empty swatches, plus any extra entries the page passes in (for
 * example the highlighted lot).
 */
export default function GridLegend({ children }: GridLegendProps) {
  return (
    <div className="grid-legend">
      <span className="legend-item">
        <span className="legend-box sealed" /> Sealed
      </span>
      <span className="legend-item">
        <span className="legend-box opened" /> Opened
      </span>
      <span className="legend-item">
        <span className="legend-box" /> Empty
      </span>
      {children}
    </div>
  );
}
