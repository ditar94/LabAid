/**
 * Screens and interactive states the visual regression suite photographs.
 *
 * Every screen is photographed for every role at rest, and the popups, menus
 * and dialogs people open most are photographed open, because that is where
 * layout bugs hide (a clipped vial card in Safari reached a customer that
 * way). Supervisor and read-only differ from admin and tech only in which
 * buttons show, so they are tagged @desktop-and-phone and the config runs
 * them on bench desktop and phone only. Tests that only make sense on one
 * kind of device are left out of the other projects by tag, not skipped, so
 * the report lists only screens that were really compared.
 */
import { test, expect, type Page } from "@playwright/test";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import path from "node:path";
import { LAB_SCREENS, ROLES, SUPER_ADMIN, SUPER_ADMIN_SCREENS, authFile, type Role } from "./roles";

/** Waits until the page and its web fonts have settled. */
async function settle(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle");
  // Until the Google Fonts stylesheet has loaded, no @font-face exists, so
  // document.fonts.load() below resolves at once with nothing loaded and the
  // shot can come out in the fallback font. Wait for the stylesheet (the
  // marketing pages also load it as media="print" and swap it in on load;
  // app.html links it plainly, so media is empty there) and for the font.
  await page.waitForFunction(() =>
    [...document.querySelectorAll<HTMLLinkElement>('link[href*="fonts.googleapis.com/css"]')].every(
      (l) => l.media !== "print" && l.sheet !== null,
    ),
  );
  // Ask for the regular weight ourselves rather than wait for text to use it;
  // the wait passes once it has actually loaded.
  await page.waitForFunction(
    async () => (await document.fonts.load('400 16px "Plus Jakarta Sans"')).length > 0,
    undefined,
    { polling: 500 },
  );
  // Loading placeholders (dashboard counts, table skeletons) mean data is still on its way.
  await expect(page.locator(".shimmer")).toHaveCount(0);
  await page.evaluate(async () => {
    // Browsers fetch each font weight only when text first uses it, so a
    // weight could still be arriving when the screenshot is taken and shift
    // the lines below it. Load every weight the app uses up front.
    const weights = ["300", "400", "500", "600", "700", "800"];
    await Promise.all([
      ...weights.map((w) => document.fonts.load(`${w} 16px "Plus Jakarta Sans"`)),
      document.fonts.load('italic 400 16px "Plus Jakarta Sans"'),
      ...["400", "500", "600"].map((w) => document.fonts.load(`${w} 16px "JetBrains Mono"`)),
    ]);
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

/**
 * Go to a screen and wait until it has stopped loading and animating, so the screenshot is the
 * same on every run.
 */
async function open(page: Page, screen: string): Promise<void> {
  await page.goto(`/${screen}`);
  await settle(page);
}

// Serve Google Fonts from one cache shared by the base and PR runs, so both
// render with the same bytes and a slow or failed font request can't make
// screens differ.
const fontCache = process.env.VISUAL_FONT_CACHE;
test.beforeEach(async ({ page }) => {
  // Turn off CSS transitions and animations from the first paint, so nothing
  // is measured or photographed mid-move.
  await page.addInitScript(() => {
    const style = document.createElement("style");
    style.textContent =
      "*,*::before,*::after{transition:none!important;animation:none!important;scroll-behavior:auto!important}";
    document.addEventListener("DOMContentLoaded", () => document.head.appendChild(style));
  });
  if (!fontCache) return;
  await page.route(/^https:\/\/fonts\.(googleapis|gstatic)\.com\//, async (route) => {
    const file = path.join(fontCache, createHash("sha1").update(route.request().url()).digest("hex"));
    if (!existsSync(file)) {
      const res = await route.fetch();
      mkdirSync(fontCache, { recursive: true });
      // Workers share this cache and the first tests of a run all fetch the
      // same fonts at once. Writing in place let another worker read a
      // half-written font, or a font whose .type wasn't written yet, and that
      // page fell back to the system font. So each file goes to a private
      // name first and is renamed into place in one step, the type before
      // the body (the body's presence is what other workers check).
      const tmp = `${file}.${process.pid}.${Math.random().toString(36).slice(2)}.tmp`;
      writeFileSync(tmp, res.headers()["content-type"] ?? "");
      renameSync(tmp, `${file}.type`);
      writeFileSync(tmp, await res.body());
      renameSync(tmp, file);
    }
    await route.fulfill({
      body: readFileSync(file),
      contentType: readFileSync(`${file}.type`, "utf8"),
      headers: { "access-control-allow-origin": "*" },
    });
  });
});

for (const role of ROLES) {
  const tag = role === "supervisor" || role === "read_only" ? ["@desktop-and-phone"] : [];
  test.describe(role, { tag }, () => {
    test.use({ storageState: authFile(role) });

    for (const screen of LAB_SCREENS) {
      test(screen, async ({ page }) => {
        await open(page, screen);
        await expect(page).toHaveScreenshot(`${role}/${screen.replace("/", "-")}.png`, { fullPage: true });
      });
    }
  });
}

// LabAid staff run the platform from a desk and, now and then, a phone.
test.describe(SUPER_ADMIN, { tag: ["@desktop-and-phone"] }, () => {
  test.use({ storageState: authFile(SUPER_ADMIN) });

  for (const screen of SUPER_ADMIN_SCREENS) {
    test(screen, async ({ page }) => {
      await open(page, screen);
      await expect(page).toHaveScreenshot(`${SUPER_ADMIN}/${screen}.png`, {
        fullPage: true,
        stylePath: path.join(__dirname, "hide-fetch-time.css"),
      });
    });
  }

  test("demo labs tab", async ({ page }) => {
    await open(page, "demos");
    await page.getByRole("tab", { name: /^Demo Labs/ }).click();
    await settle(page);
    await expect(page).toHaveScreenshot(`${SUPER_ADMIN}/open/demo-labs.png`, { fullPage: true });
  });
});

// Interactive states, as a lab admin (sees every button) and a tech (the
// person at the bench).
for (const role of ["lab_admin", "tech"] as Role[]) {
  test.describe(`${role} open`, () => {
    test.use({ storageState: authFile(role) });
    const shot = (page: Page, name: string) => expect(page).toHaveScreenshot(`${role}/open/${name}.png`);

    // The menu is a drawer only on phones.
    test("phone menu", { tag: "@phone-only" }, async ({ page }) => {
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
        // The open dialog titles the vial by its reagent; IVD kits have a name and no
        // target or fluorochrome, which once rendered as a bare "-".
        if (name === "first") {
          await card.getByRole("button", { name: "Open", exact: true }).click();
          const confirm = page.locator(".open-vial-dialog");
          await expect(confirm).toBeVisible();
          await animationsDone(page);
          await shot(page, "storage-open-vial");
          await confirm.getByRole("button", { name: "Cancel" }).click();
          await expect(confirm).toBeHidden();
          await cell.click();
          await expect(card.getByRole("button", { name: "Close" })).toBeVisible();
        }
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

    // Ordering a reagent that isn't in inventory yet opens the reagent form
    // inside the order. Its heading once wrapped one word per line on phones.
    test("new order for a new reagent", async ({ page }) => {
      await open(page, "orders");
      await page.getByRole("button", { name: /New Order/ }).first().click();
      await page.getByRole("button", { name: /New reagent \(not in inventory yet\)/ }).click();
      await expect(page.locator(".order-new-reagent")).toBeVisible();
      await animationsDone(page);
      await shot(page, "new-order-new-reagent");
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

    // The reagent-lot and cocktail-lot document popups share their rows,
    // upload fields and delete prompt, so photograph both.
    if (role === "lab_admin") test("lot documents", async ({ page }) => {
      await open(page, "inventory");
      await page.locator(".inventory-card-header").first().click();
      await page.locator(".action-menu-trigger").first().click();
      await page.locator(".action-menu-item").filter({ hasText: "Docs" }).first().click();
      await expect(page.getByRole("heading", { name: /Documents for Lot/ })).toBeVisible();
      await animationsDone(page);
      await shot(page, "lot-documents");
    });

    // The lot menu's Edit, Fail QC and Archive popups, so a change to the
    // shared lot dialogs shows up here.
    for (const [item, heading, name] of [
      ["Edit", /^Edit Lot$/, "lot-edit"],
      ["Fail QC", /^Fail QC for Lot/, "lot-fail-qc"],
      ["Archive", /^Archive Lot/, "lot-archive"],
    ] as const) {
      if (role === "lab_admin") test(`lot ${item.toLowerCase()} popup`, async ({ page }) => {
        await open(page, "inventory");
        await page.locator(".inventory-card-header").first().click();
        await page.locator(".action-menu-trigger").first().click();
        await page.locator(".action-menu-item").filter({ hasText: new RegExp(`^\\W*${item}$`) }).first().click();
        await expect(page.getByRole("heading", { name: heading })).toBeVisible();
        await animationsDone(page);
        await shot(page, name);
      });
    }

    if (role === "lab_admin") test("cocktail documents", async ({ page }) => {
      await open(page, "cocktails");
      await page.getByText("T-Cell Panel").first().click();
      await page.getByText("CK-2026-001").first().click();
      await page.getByRole("button", { name: /^Documents/ }).first().click();
      await expect(page.getByRole("heading", { name: "Documents", exact: true })).toBeVisible();
      await animationsDone(page);
      await shot(page, "cocktail-documents");
    });

    test("supply detail", async ({ page }) => {
      await open(page, "supplies");
      await page.getByText("10 mL serological pipettes").first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "supply-detail");
    });

    // The stock rows of this form ran together on phones (no gap between rows).
    if (role === "lab_admin") test("supply edit form", async ({ page }) => {
      await open(page, "supplies");
      await page.getByText("10 mL serological pipettes").first().click();
      await page.getByRole("button", { name: /^Edit/ }).first().click();
      const stock = page.locator("fieldset.supply-form-section");
      await stock.scrollIntoViewIfNeeded();
      await expect(stock).toBeInViewport();
      await animationsDone(page);
      await shot(page, "supply-edit");
    });

    test("cocktail info", async ({ page }) => {
      await open(page, "cocktails");
      await page.locator(".cocktail-info-btn").first().click();
      await expect(page.getByRole("dialog")).toBeVisible();
      await shot(page, "cocktail-info");
    });

    // Techs prepare cocktail batches too. The form lists each ingredient by
    // its recipe number with a lot picker.
    test("prepare cocktail lot", async ({ page }) => {
      await open(page, "cocktails");
      // The button is on the expanded recipe card; the name opens it.
      await page.locator(".cocktail-card .inventory-title").first().click();
      await page.getByRole("button", { name: "Prepare Lot" }).first().click();
      await expect(page.getByRole("dialog", { name: /Prepare lot for/ })).toBeVisible();
      await shot(page, "prepare-cocktail-lot");
    });

    // A USB barcode scanner types the code as fast keystrokes and presses Enter.
    test("scan search result", async ({ page }) => {
      await open(page, "scan-search");
      await page.getByPlaceholder(/Scan barcode/).pressSequentially("CD45", { delay: 5 });
      await page.keyboard.press("Enter");
      // networkidle can pass before the lookup request starts, which caught
      // the button mid-"Looking up..." on iPhone Safari; wait for the search
      // results' designation filter, which shows only once results are in.
      await expect(page.locator('select:has(option[value="ivd"])')).toBeVisible();
      await settle(page);
      await shot(page, "scan-result");
    });

    // A barcode LabAid hasn't seen opens the new-lot form. This code matches no
    // vendor format, so the lookup stays local (no FDA database call).
    test("register new lot from scan", async ({ page }) => {
      await open(page, "scan-search");
      await page.getByPlaceholder(/Scan barcode/).pressSequentially("ZZ998877665544", { delay: 5 });
      await page.keyboard.press("Enter");
      await expect(page.locator(".register-form")).toBeVisible();
      await settle(page);
      await shot(page, "register-lot");
    });

    // Techs request reagents instead, so they have no New Reagent button.
    if (role === "lab_admin") test("new reagent form", async ({ page }) => {
      await open(page, "inventory");
      await page.getByRole("button", { name: "+ New Reagent" }).first().click();
      await expect(page.locator(".modal-content").first()).toBeVisible();
      await shot(page, "new-reagent");
    });

    // The recipe form once had its own small, faint labels and touching fields,
    // unlike every other popup.
    if (role === "lab_admin") test("new cocktail form", async ({ page }) => {
      await open(page, "cocktails");
      await page.getByRole("button", { name: "+ New", exact: true }).click();
      await expect(page.locator(".cf-modal")).toBeVisible();
      await shot(page, "new-cocktail");
    });

    // An expanded reagent card: its buttons (Edit Reagent, + New Lot) and lot
    // cards. The IVD kit has the long name and once said "Edit Antibody" here,
    // a change no screenshot caught because none showed an expanded card.
    test("expanded IVD kit card", async ({ page }) => {
      await open(page, "inventory");
      const card = page.locator("[data-antibody-id]").filter({ hasText: "6-Color TBNK" }).first();
      await card.click();
      const expanded = page.locator(".inventory-card.expanded");
      await expect(expanded.getByText("Show inactive")).toBeVisible();
      // The grid reveals cards as they scroll in; shot off-screen, the card
      // came out as blank page background.
      await expanded.evaluate((el) => el.scrollIntoView({ block: "start" }));
      await animationsDone(page);
      await expect(expanded).toHaveScreenshot(`${role}/open/inventory-kit-expanded.png`);
    });
  });
}

// Screens for people who aren't signed in: the legal pages (the one copy of the
// Terms and Privacy Policy, linked from the homepage, pricing and about pages)
// and the sign-in, sign-up, password reset and first-run setup cards.
test.describe("signed out", () => {
  for (const screen of ["terms", "privacy", "login", "signup", "forgot-password", "setup"]) {
    test(screen, async ({ page }) => {
      await open(page, screen);
      await expect(page).toHaveScreenshot(`signed-out/${screen}.png`, { fullPage: true });
    });
  }

  // The "Check your email" note once sent sat dark-on-dark and was all but invisible.
  test("password reset sent", async ({ page }) => {
    await open(page, "forgot-password");
    await page.getByRole("textbox").first().fill("nobody@visuallab.io");
    await page.getByRole("button", { name: "Send Reset Link" }).click();
    await expect(page.getByText("Check your email for a reset link.")).toBeVisible();
    await expect(page).toHaveScreenshot("signed-out/forgot-password-sent.png", { fullPage: true });
  });
});
