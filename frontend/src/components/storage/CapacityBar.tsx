/** Bar showing how full a storage unit is. */

interface CapacityBarProps {
  occupied: number;
  total: number;
}

/**
 * Color for a fill level: red from 90% full, amber from 70%, so a box that is nearly full
 * stands out before it overflows.
 */
export function capacityFillClass(occupiedPercent: number): string {
  if (occupiedPercent >= 90) return "fill-danger";
  if (occupiedPercent >= 70) return "fill-warning";
  return "fill-ok";
}

/** How full a storage unit is, as a colored bar with the count. */
export default function CapacityBar({ occupied, total }: CapacityBarProps) {
  const percent = total > 0 ? Math.round((occupied / total) * 100) : 0;
  const fillClass = capacityFillClass(percent);

  return (
    <div className="capacity-bar">
      <div className={`capacity-fill ${fillClass}`} style={{ width: `${percent}%` }} />
      <span className="capacity-label">
        {occupied}/{total}
      </span>
    </div>
  );
}
