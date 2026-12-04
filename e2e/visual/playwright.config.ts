/**
 * Playwright config for the visual regression suite.
 *
 * run.sh starts two copies of LabAid on identical data: the base branch and
 * the PR. It runs this suite once against the base with --update-snapshots to
 * record the reference screenshots, then against the PR to compare. Any pixel
 * that changed shows up in the HTML report as expected / actual / diff.
 */
import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

const baseURL = process.env.VISUAL_URL;
if (!baseURL) {
  throw new Error("Set VISUAL_URL to the LabAid build to photograph (run.sh does this)");
}
const baselineDir = path.resolve(process.env.VISUAL_BASELINE_DIR ?? "visual-baseline");

// Lets a machine with a preinstalled Chromium of another revision run the suite.
const chromiumLaunch = process.env.PW_CHROMIUM_PATH
  ? { launchOptions: { executablePath: process.env.PW_CHROMIUM_PATH } }
  : {};

export default defineConfig({
  testDir: ".",
  // run.sh runs the role checks (roles.spec.ts) and the phone width checks
  // (fit.spec.ts) as separate passes that must pass outright; the screenshot
  // pass is screens.spec.ts.
  testMatch: { roles: "roles.spec.ts", fit: "fit.spec.ts" }[process.env.VISUAL_SUITE ?? ""] ?? "screens.spec.ts",
  globalSetup: "./global-setup.ts",
  outputDir: process.env.VISUAL_OUTPUT_DIR ?? "visual-results",
  // Every screenshot is a separate test, so a change on one screen doesn't
  // hide changes on the screens after it.
  fullyParallel: true,
  workers: process.env.CI ? 2 : 4,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"], ["html", { open: "never", outputFolder: process.env.VISUAL_REPORT_DIR ?? "visual-report" }]],
  snapshotPathTemplate: `${baselineDir}/{projectName}/{arg}{ext}`,
  expect: {
    // The audit log page is very tall; WebKit needs time to capture it.
    timeout: 30_000,
    toHaveScreenshot: {
      animations: "disabled",
      caret: "hide",
      scale: "css",
      // Both builds render on the same machine from the same data, so any
      // changed pixel is a real change.
      maxDiffPixels: 0,
    },
  },
  use: { baseURL, trace: "off" },
  // Where labs actually use LabAid: bench PCs (Chrome or Edge, both Chromium)
  // and Macs (Safari), iPads at the bench, and phones. Tags in screens.spec.ts
  // keep device-specific tests to the projects they apply to.
  projects: [
    { name: "desktop-chromium", grepInvert: /@phone-only/, use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 }, ...chromiumLaunch } },
    { name: "desktop-safari", grepInvert: /@phone-only|@desktop-and-phone/, use: { ...devices["Desktop Safari"], viewport: { width: 1440, height: 900 } } },
    { name: "ipad-safari", grepInvert: /@phone-only|@desktop-and-phone/, use: { ...devices["iPad (gen 7)"] } },
    { name: "iphone-safari", use: { ...devices["iPhone 13"] } },
  ],
});
