/** Small helpers shared by the supplies pages. */
import type { Supply, SupplyBatch } from "../api/types";
import { formatDate } from "./format";

/** The API's error message, or a fallback. */
export const errorDetail = (err: unknown, fallback: string) => {
  const detail = (err as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  return typeof detail === "string" ? detail : fallback;
};

/** "Lot A1 · exp 3/1/2027", or "No lot" for an untracked supply's stock. */
export function batchLabel(b: SupplyBatch): string {
  const parts = [b.lot_number ? `Lot ${b.lot_number}` : "No lot"];
  if (b.expiration_date) parts.push(`exp ${formatDate(b.expiration_date)}`);
  if (b.is_expired) parts.push("expired");
  return parts.join(" · ");
}

/** Active supplies that are below their reorder level or have run out, emptiest first. */
export function lowSupplies(supplies: Supply[]): Supply[] {
  return supplies
    .filter((s) => s.is_active && (s.is_low || s.on_hand === 0))
    .sort((a, b) => a.on_hand - b.on_hand || a.name.localeCompare(b.name));
}
