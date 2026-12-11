/**
 * Format a date string or Date to a localized short date (e.g. "1/15/2026").
 * Returns an em-dash "—" for null/undefined values.
 *
 * Replaces 15+ inline `new Date(...).toLocaleDateString()` calls across the app.
 */
export function formatDate(value: string | Date | null | undefined): string {
  if (!value) return "\u2014";
  return new Date(value).toLocaleDateString();
}

/**
 * Format an amount as US dollars with cents and thousands separators ("$4,720.00"),
 * so order totals and spend reports read the same everywhere.
 */
export function formatMoney(amount: string | number): string {
  return Number(amount).toLocaleString("en-US", { style: "currency", currency: "USD" });
}

/**
 * An antibody's display name: an IVD kit's product name, else "CD3-PE".
 * IVD kits have no target or fluorochrome, so formatting those alone shows "None None".
 * Matches the API's `antibody_label`.
 */
export function antibodyLabel(ab: { name?: string | null; target?: string | null; fluorochrome?: string | null }): string {
  return ab.name || [ab.target, ab.fluorochrome].filter(Boolean).join("-") || "Unnamed";
}

/** Today's local date as YYYY-MM-DD, comparable with the API's date strings. */
export function todayISO(): string {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

/**
 * Format a date string or Date to a localized date+time string (e.g. "1/15/2026, 3:45:00 PM").
 * Returns an em-dash "—" for null/undefined values.
 */
export function formatDateTime(value: string | Date | null | undefined): string {
  if (!value) return "\u2014";
  return new Date(value).toLocaleString();
}

/**
 * A compact date and time for narrow history tables ("12/2, 4:35 PM"), so a row fits on
 * one line in a phone popup. The year shows only when it isn't this year ("12/2/25, 4:35 PM");
 * callers keep the full timestamp in a tooltip.
 */
export function formatDateTimeShort(value: string | Date | null | undefined): string {
  if (!value) return "\u2014";
  const d = new Date(value);
  const thisYear = d.getFullYear() === new Date().getFullYear();
  const date = d.toLocaleDateString(undefined, thisYear ? { month: "numeric", day: "numeric" } : { dateStyle: "short" });
  return `${date}, ${d.toLocaleTimeString(undefined, { timeStyle: "short" })}`;
}

const ACTION_LABEL_OVERRIDES: Record<string, string> = {
  "support.impersonate_start": "Support session started",
  "support.impersonate_end": "Support session ended",
  "user.login": "Signed in",
  "user.login_sso": "Signed in with SSO",
  "user.login_failed": "Failed sign-in",
  "user.locked_out": "Account locked",
};

/**
 * Turn an audit action key into readable text, e.g. "lot.qc_approved" -> "Lot QC approved".
 * The raw key stays in CSV exports, where it is easier to filter on.
 */
export function formatAuditAction(action: string): string {
  if (ACTION_LABEL_OVERRIDES[action]) return ACTION_LABEL_OVERRIDES[action];
  const text = action
    .split(/[._]/)
    .filter(Boolean)
    .map((word) => (word === "qc" ? "QC" : word))
    .join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
