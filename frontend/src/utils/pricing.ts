/**
 * LabAid list prices, in whole US dollars, for every screen that shows them.
 *
 * Stripe charges whatever STRIPE_PRICE_ID, STRIPE_MONTHLY_PRICE_ID and
 * STRIPE_ENTERPRISE_PRICE_ID point at, so change these together with the
 * Stripe prices (see docs/STRIPE.md). The marketing pages (index.html,
 * pricing.html) are static HTML and carry their own copies.
 */

export type BillingInterval = "year" | "month";

export const STANDARD_YEARLY = 2400;
export const STANDARD_MONTHLY = 249;
export const ENTERPRISE_YEARLY = 5400;

/** What Enterprise adds over Standard, as shown on the checkout and billing screens. Keep pricing.html in step. */
export const ENTERPRISE_FEATURES = [
  "Everything in Standard",
  "Single sign-on with Microsoft Entra ID or Google Workspace",
  "Done-for-you setup: we import your antibodies, lots and storage layout",
  "Priority support, with a reply within one business day",
  "Help with purchasing paperwork: vendor registration, W-9 and security questionnaires",
];

/** What a lab saves in a year by paying Standard yearly instead of monthly. */
export const STANDARD_YEARLY_SAVINGS = STANDARD_MONTHLY * 12 - STANDARD_YEARLY;

/** Format whole dollars as "$2,400". */
export function usd(amount: number): string {
  return `$${amount.toLocaleString("en-US")}`;
}

/** A yearly price shown per month, as "$200". */
export function perMonth(yearly: number): string {
  return usd(Math.round(yearly / 12));
}
