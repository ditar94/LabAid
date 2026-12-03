/**
 * Screens and interactive states the visual regression suite photographs.
 *
 * Every screen is photographed for every role at rest, and the popups, menus
 * and dialogs people open most are photographed open, because that is where
 * layout bugs hide (a clipped vial card in Safari reached a customer that
 * way). Supervisor and read-only differ from admin and tech only in which
 * buttons show, so they run on bench desktop and phone only.
 */
import { test, expect, type Page } from "@playwright/test";
import { ROLES, authFile, type Role } from "./roles";

const SCREENS = [
  "dashboard", "inventory", "inventory/count", "scan-search", "storage", "cocktails",
  "orders", "supplies", "supplies/count", "audit", "reports", "users", "billing", "settings",
];

/** Waits until the page and its web fonts have settled. */
async function settle(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle");
  await page.evaluate(async () => {
    await document.fonts.ready;
    // Chromium can keep a <select>'s text where it sat in the fallback font
    // (1px off) when the web font arrives after first paint. Re-laying the
    // selects out once the font is in makes every run render them alike.
    for (const el of document.querySelectorAll<HTMLElement>("select")) {
      el.style.display = "none";
      void el.offsetHeight;
      el.style.display = "";
    }
  });
}

/** Waits for running CSS animations, such as a dialog scaling in, to end. */
async function animationsDone(page: Page): Promise<void> {
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        // Looping animations (a pulsing highlight) never finish.
        .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity)
        .map((a) => a.finished.catch(() => undefined)),
    ),
  );
}

async function open(page: Page, screen: string): Promise<void> {
  await page.goto(`/${screen}`);
  await settle(page);
}

const isPhone = (projectName: string) => projectName === "iphone-safari";

for (const role of ROLES) {
  test.describe(role, () => {
    test.use({ storageState: authFile(role) });
    test.beforeEach(({}, info) => {
      test.skip(
        (role === "supervisor" || role === "read_only") &&
          !["desktop-chromium", "iphone-safari"].includes(info.project.name),
        "covered on bench desktop and phone",
      );
    });

    for (const screen of SCREENS) {
      test(screen, async ({ page }) => {
        await open(page, screen);
        await expect(page).toHaveScreenshot(`${role}/${screen.replace("/", "-")}.png`, { fullPage: true });
      });
    }
  });
}

// Interactive states, as a lab admin (sees every button) and a tech (the
// person at the bench).
for (const role of ["lab_admin", "tech"] as Role[]) {
  test.describe(`${role} open`, () => {
    test.use({ storageState: authFile(role) });
    const shot = (page: Page, name: string) => expect(page).toHaveScreenshot(`${role}/open/${name}.png`);

    test("phone menu", async ({ page }, info) => {
      test.skip(!isPhone(info.project.name), "the menu is a drawer only on phones");
      await open(page, "dashboard");
      await page.locator(".hamburger-btn").click();
      await expect(page.locator(".sidebar.sidebar-open")).toBeInViewport();
      await shot(page, "menu");
    });

    test("storage unit and corner vial cards", async ({ page }, info) => {
      await open(page, "storage");
      await page.getByText("IVD Kit Fridge", { exact: false }).first().click();
      const cells = page.getByRole("dialog").locator(".grid-cell.occupied-clickable");
      await expect(cells.first()).toBeVisible();
      // The vial card is placed from the cell's position; measured while the
      // dialog is still scaling in, it would land a pixel off at random.
      await animationsDone(page);
      await shot(page, "storage-unit");
      // First and last vial: the cards that sit against the screen edges.
      const card = page.locator(".cell-popout");
      for (const [name, cell] of [["first", cells.first()], ["last", cells.last()]] as const) {
        // Hover first, as a mouse user would, and let the preview settle
        // before the click grows it; otherwise the final spot depends on timing.
        if (!info.project.use.isMobile) {
          await cell.hover();
          await expect(card).toBeVisible();
        }
        await cell.click();
        await expect(card.getByRole("button", { name: "Close" })).toBeVisible();
        await shot(page, `storage-vial-${name}`);
        await card.getByRole("button", { name: "Close" }).click();
        // On desktop, hovering a vial previews its card, so move off the grid.
        if (!info.project.use.isMobile) await page.mouse.move(0, 0);
        await expect(card).toBeHidden();
      }
    });

    test("new order", async ({ page }) => {
      await open(page, "orders");
      await page.getByRole("button", { name: /New Order/ }).first().click();
      await expect(page.getByRole("dialog").or(page.locator(".modal-content")).first()).toBeVisible();
      await shot(page, "new-order");
    });

    test("receive order", async ({ page }) => {
      await open(page, "orders");
      await page.getByRole("button", { name: "Receive", exact: true }).first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "receive-order");
    });

    test("order documents", async ({ page }) => {
      await open(page, "orders");
      await page.getByRole("button", { name: "Documents", exact: true }).first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "order-documents");
    });

    test("supply detail", async ({ page }) => {
      await open(page, "supplies");
      await page.getByText("10 mL serological pipettes").first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "supply-detail");
    });

    test("cocktail info", async ({ page }) => {
      await open(page, "cocktails");
      await page.locator(".cocktail-info-btn").first().click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await shot(page, "cocktail-info");
    });

    // A USB barcode scanner types the code as fast keystrokes and presses Enter.
    test("scan search result", async ({ page }) => {
      await open(page, "scan-search");
      await page.getByPlaceholder(/Scan barcode/).pressSequentially("CD45", { delay: 5 });
      await page.keyboard.press("Enter");
      await settle(page);
      await shot(page, "scan-result");
    });

    test("new reagent form", async ({ page }) => {
      test.skip(role === "tech", "techs request reagents instead");
      await open(page, "inventory");
      await page.getByRole("button", { name: /New Antibody|New Reagent/ }).first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "new-reagent");
    });
  });
}
