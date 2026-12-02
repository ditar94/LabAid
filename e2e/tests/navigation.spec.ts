/**
 * Sidebar navigation while a page's code is slow to download.
 *
 * Production sometimes takes ~20 s to answer a request. Sidebar clicks used to
 * look ignored while the page's chunk downloaded, because the old page and
 * highlight stayed on screen. A click must now register at once.
 */
import { test, expect } from "./fixtures";

test("a sidebar click registers at once while the page's code is still downloading", async ({
  labPage: page,
}) => {
  // Hold every page chunk until the assertions below have run.
  let release!: () => void;
  const released = new Promise<void>((resolve) => (release = resolve));
  await page.route(/\/assets\/[A-Za-z]+Page-[\w-]+\.js$/, async (route) => {
    await released;
    await route.continue();
  });

  await page.goto("/dashboard");
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();

  // On phones the sidebar sits behind the menu button and closes after a tap.
  const menuButton = page.getByRole("button", { name: "Open menu" });
  const isPhone = await menuButton.isVisible();
  if (isPhone) await menuButton.click();

  const reagents = page.getByRole("link", { name: "Reagents" });
  await reagents.click();
  await expect(page).toHaveURL(/\/inventory$/, { timeout: 2_000 });
  await expect(reagents).toHaveClass(/active/, { timeout: 2_000 });
  await expect(page.getByRole("status").filter({ hasText: "Loading" })).toBeVisible({ timeout: 2_000 });

  // The sidebar stays usable while the page loads.
  if (isPhone) await menuButton.click();
  await expect(page.getByRole("link", { name: "Orders" })).toBeVisible();

  release();
  await expect(page.getByRole("heading", { name: "Reagents" })).toBeVisible();
});
