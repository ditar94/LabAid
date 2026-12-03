/** Shared stock wording, so antibody and supply cards read the same way. */

export type StockStatus = "ok" | "low" | "out" | "over";

/** "box" → "boxes", "bottle" → "bottles", unchanged for a count of one. */
export function pluralize(unit: string, count: number): string {
  if (count === 1) return unit;
  if (/(s|x|z|ch|sh)$/i.test(unit)) return `${unit}es`;
  if (/[^aeiou]y$/i.test(unit)) return `${unit.slice(0, -1)}ies`;
  return `${unit}s`;
}

/**
 * Out at zero; low below the reorder level and over above the max stock (each
 * only when set); otherwise OK. The backend's is_low / is_over use the same rules.
 */
export function stockStatus(
  count: number,
  reorderAt: number | null | undefined,
  maxAt?: number | null,
): StockStatus {
  if (count <= 0) return "out";
  if (reorderAt != null && count < reorderAt) return "low";
  if (maxAt != null && count > maxAt) return "over";
  return "ok";
}

export const STOCK_STATUS_LABEL: Record<StockStatus, string> = { ok: "OK", low: "Low", out: "Out", over: "Overstocked" };
export const STOCK_STATUS_BADGE: Record<StockStatus, string> = {
  ok: "badge-green",
  low: "badge-yellow",
  out: "badge-red",
  over: "badge-orange",
};

/** The reorder level and max as one short line, e.g. "Reorder at 3 · Max 10". */
export function stockLevelsText(reorderAt: number | null | undefined, maxAt: number | null | undefined): string {
  if (reorderAt == null && maxAt == null) return "No reorder level set";
  return [reorderAt != null ? `Reorder at ${reorderAt}` : null, maxAt != null ? `Max ${maxAt}` : null]
    .filter(Boolean)
    .join(" · ");
}

/** "2 cases + 3 boxes" for a count in units, when the item is bought in packs. */
export function inPackages(units: number, unit: string, packageName: string | null, perPackage: number): string | null {
  if (!packageName || perPackage <= 1 || units < perPackage) return null;
  const packs = Math.floor(units / perPackage);
  const rest = units % perPackage;
  const packText = `${packs} ${pluralize(packageName, packs)}`;
  return rest ? `${packText} + ${rest} ${pluralize(unit, rest)}` : packText;
}
