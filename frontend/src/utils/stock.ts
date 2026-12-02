/** Shared stock wording, so antibody and supply cards read the same way. */

export type StockStatus = "ok" | "low" | "out";

/** "box" → "boxes", "bottle" → "bottles", unchanged for a count of one. */
export function pluralize(unit: string, count: number): string {
  if (count === 1) return unit;
  if (/(s|x|z|ch|sh)$/i.test(unit)) return `${unit}es`;
  if (/[^aeiou]y$/i.test(unit)) return `${unit.slice(0, -1)}ies`;
  return `${unit}s`;
}

/** Out at zero; low below the reorder level (if one is set); otherwise OK. */
export function stockStatus(count: number, reorderAt: number | null | undefined): StockStatus {
  if (count <= 0) return "out";
  if (reorderAt != null && count < reorderAt) return "low";
  return "ok";
}

export const STOCK_STATUS_LABEL: Record<StockStatus, string> = { ok: "OK", low: "Low", out: "Out" };
export const STOCK_STATUS_BADGE: Record<StockStatus, string> = {
  ok: "badge-green",
  low: "badge-yellow",
  out: "badge-red",
};

/** "2 cases + 3 boxes" for a count in units, when the item is bought in packs. */
export function inPackages(units: number, unit: string, packageName: string | null, perPackage: number): string | null {
  if (!packageName || perPackage <= 1 || units < perPackage) return null;
  const packs = Math.floor(units / perPackage);
  const rest = units % perPackage;
  const packText = `${packs} ${pluralize(packageName, packs)}`;
  return rest ? `${packText} + ${rest} ${pluralize(unit, rest)}` : packText;
}
