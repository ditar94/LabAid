/**
 * Every screen fits a phone: nothing makes the person scroll sideways.
 *
 * A table that scrolls sideways inside its box hides columns on a phone
 * (Denny found this on the super admin Labs list), so this fails on the page
 * itself being wider than the screen and on any box on it that scrolls
 * sideways. Wide tables should become cards on phones (the .mobile-cards
 * class with a data-label on each cell).
 *
 * run.sh runs this file on its own (VISUAL_SUITE=fit) against the PR build,
 * on iPhone only, before the screenshot comparison. A failure fails the check
 * outright; the visual-change-reviewed label can't wave it through.
 */
import { test, expect } from "@playwright/test";
import { LAB_SCREENS, ROLES, SUPER_ADMIN, SUPER_ADMIN_SCREENS, authFile } from "./roles";

const SIGNED_OUT = "signed out";

const ACCOUNT_SCREENS: [string, string[]][] = [
  ...ROLES.map((role): [string, string[]] => [role, LAB_SCREENS]),
  [SUPER_ADMIN, SUPER_ADMIN_SCREENS],
  // Visitors reach the legal pages from the homepage footer without signing in.
  [SIGNED_OUT, ["terms", "privacy"]],
];

for (const [account, screens] of ACCOUNT_SCREENS) {
  test.describe(account, () => {
    if (account !== SIGNED_OUT) test.use({ storageState: authFile(account) });

    for (const screen of screens) {
      test(screen, async ({ page }) => {
        await page.goto(`/${screen}`);
        await page.waitForLoadState("networkidle");
        await page.evaluate(() => document.fonts.ready);
        const overflow = await page.evaluate(() => {
          const found: string[] = [];
          const root = document.documentElement;
          if (root.scrollWidth > root.clientWidth + 1) {
            found.push(`the page is ${root.scrollWidth}px wide on a ${root.clientWidth}px screen`);
          }
          for (const el of document.querySelectorAll<HTMLElement>("body *")) {
            const { overflowX } = getComputedStyle(el);
            if (overflowX !== "auto" && overflowX !== "scroll") continue;
            if (el.clientWidth === 0 || el.scrollWidth <= el.clientWidth + 1) continue;
            const what = el.querySelector("th")?.textContent?.trim() || el.className || el.tagName;
            found.push(`a box scrolls sideways (${el.scrollWidth}px in ${el.clientWidth}px), starting "${what}"`);
          }
          return found;
        });
        expect(overflow, "Sideways scrolling on a phone").toEqual([]);
      });
    }
  });
}
