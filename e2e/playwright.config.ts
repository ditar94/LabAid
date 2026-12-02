/**
 * Playwright config for the LabAid smoke suite.
 *
 * The suite runs against a deployed environment named by BASE_URL (staging in
 * the deploy pipeline). Every run signs up its own lab, so no credentials are
 * stored anywhere.
 */
import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.BASE_URL;
if (!baseURL) {
  throw new Error("Set BASE_URL to the LabAid environment to test, e.g. https://labaid-staging.onrender.com");
}

export default defineConfig({
  testDir: "./tests",
  // One worker, in order: the tests share one signed-up lab, and signup is
  // rate-limited to 3 per minute per IP.
  workers: 1,
  fullyParallel: false,
  retries: 1,
  forbidOnly: !!process.env.CI,
  // Staging runs on a free instance that cold-starts, so the first requests
  // after a deploy can take most of a minute.
  timeout: 3 * 60_000,
  expect: { timeout: 30_000 },
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL,
    trace: "on-first-retry",
    actionTimeout: 30_000,
    navigationTimeout: 90_000,
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // Lets a machine with a preinstalled Chromium of a different revision
        // run the suite without downloading browsers.
        ...(process.env.PW_CHROMIUM_PATH
          ? { launchOptions: { executablePath: process.env.PW_CHROMIUM_PATH } }
          : {}),
      },
    },
    {
      // Safari at phone width, where layout bugs (clipped popups, overflowing
      // tables) show up that desktop Chromium hides. It skips the demo spec,
      // which would use up a second demo lab, and billing, which only checks
      // the redirect to Stripe's own page.
      name: "iphone-webkit",
      testIgnore: /(demo|billing)\.spec\.ts/,
      use: { ...devices["iPhone 13"] },
    },
  ],
});
