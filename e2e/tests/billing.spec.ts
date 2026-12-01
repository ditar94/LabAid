/**
 * Starting a Stripe Checkout from the Billing page.
 *
 * The test stops once the browser reaches Stripe and never enters payment
 * details. It refuses to load a live-mode session at all.
 */
import { test, expect } from "./fixtures";

test("subscribing opens a Stripe test-mode checkout", async ({ labPage: page }) => {
  test.skip(process.env.SMOKE_SKIP_STRIPE === "1", "SMOKE_SKIP_STRIPE=1");

  // Block any live-mode checkout before the browser loads it, so a staging
  // environment wired to live keys can never get as far as a real payment page.
  await page.route("https://checkout.stripe.com/**", (route) =>
    route.request().url().includes("cs_live_") ? route.abort() : route.continue(),
  );

  await page.goto("/billing");
  await page.getByRole("button", { name: "Subscribe Now" }).click();
  const modal = page.getByRole("dialog", { name: "Choose payment method" });
  await modal.getByRole("button", { name: "Continue" }).click();

  const checkout = page.waitForResponse(
    (r) => r.url().endsWith("/api/labs/billing/checkout") && r.request().method() === "POST",
  );
  await modal.getByRole("button", { name: /Pay Now/ }).click();
  const res = await checkout;
  const body = await res.json().catch(() => ({}));

  if (!res.ok()) {
    const detail = String(body.detail ?? "");
    if (/not configured/i.test(detail)) {
      throw new Error(`Billing is not configured on this environment (${res.status()}: ${detail}). Set the Stripe test-mode keys.`);
    }
    throw new Error(`Starting checkout failed with ${res.status()}: ${detail}`);
  }

  const url = String(body.url ?? "");
  if (url.includes("cs_live_")) {
    throw new Error("Checkout returned a live-mode session (cs_live_): staging must use Stripe test mode.");
  }

  await page.waitForURL(/^https:\/\/checkout\.stripe\.com\//);
  expect(page.url()).toContain("cs_test_");
});
