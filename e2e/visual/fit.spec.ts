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
import { test, expect, type Page } from "@playwright/test";
import { LAB_SCREENS, ROLES, SUPER_ADMIN, SUPER_ADMIN_SCREENS, authFile } from "./roles";

const SIGNED_OUT = "signed out";

const ACCOUNT_SCREENS: [string, string[]][] = [
  ...ROLES.map((role): [string, string[]] => [role, LAB_SCREENS]),
  [SUPER_ADMIN, SUPER_ADMIN_SCREENS],
  // Visitors reach the legal pages from the homepage footer without signing in.
  [SIGNED_OUT, ["terms", "privacy"]],
];

/**
 * Find every box on the page that scrolls sideways, every table cut off at the right
 * edge, and the page itself if it's wider than the phone.
 */
async function sidewaysScrollers(page: Page): Promise<string[]> {
  await page.evaluate(() => document.fonts.ready);
  return page.evaluate(() => {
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
    // A wide table inside a box with overflow hidden neither scrolls nor widens the
    // page: its last columns are simply cut off (Global Search results did this).
    for (const table of document.querySelectorAll<HTMLElement>("table")) {
      const { right, width } = table.getBoundingClientRect();
      if (width > 0 && right > root.clientWidth + 1) {
        const what = table.querySelector("th")?.textContent?.trim() || table.className || "table";
        found.push(`a table runs past the screen edge (to ${Math.round(right)}px on a ${root.clientWidth}px screen), starting "${what}"`);
      }
    }
    return found;
  });
}

for (const [account, screens] of ACCOUNT_SCREENS) {
  test.describe(account, () => {
    if (account !== SIGNED_OUT) test.use({ storageState: authFile(account) });

    for (const screen of screens) {
      test(screen, async ({ page }) => {
        await page.goto(`/${screen}`);
        await page.waitForLoadState("networkidle");
        const overflow = await sidewaysScrollers(page);
        expect(overflow, "Sideways scrolling on a phone").toEqual([]);
      });
    }
  });
}

// Global Search is empty until the super admin types, so its result tables
// (labs, reagents, lots) need a search to be checked at all. "4" finds CD4 and
// CD45 and the SX24 lots in the seeded lab; "Lab" finds labs.
test.describe(`${SUPER_ADMIN} search results`, () => {
  test.use({ storageState: authFile(SUPER_ADMIN) });
  for (const query of ["4", "Lab"]) {
    test(`global-search "${query}"`, async ({ page }) => {
      await page.goto("/global-search");
      const box = page.getByRole("searchbox").or(page.locator("main input")).first();
      await box.fill(query);
      await box.press("Enter");
      await expect(page.locator("main table").first()).toBeVisible();
      await page.waitForLoadState("networkidle");
      expect(await sidewaysScrollers(page), "Sideways scrolling on a phone").toEqual([]);
    });
  }
});

// Popups have their own edges: a table can sit inside the phone screen and still
// run past its card (the supply popup's History did when its times stopped wrapping).
test.describe("popups fit their card", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("supply detail", async ({ page }) => {
    await page.goto("/supplies");
    await page.getByText("10 mL serological pipettes").first().click();
    const card = page.locator(".modal-content").first();
    await expect(card).toBeVisible();
    await page.waitForLoadState("networkidle");
    const overflow = await card.evaluate((modal) => {
      // The popup's inner edge: a table that eats into the padding looks cut off.
      const edge = modal.getBoundingClientRect().right - parseFloat(getComputedStyle(modal).paddingRight);
      return [...modal.querySelectorAll("table")]
        .filter((t) => t.getBoundingClientRect().right > edge + 1)
        .map((t) => `a table runs to ${Math.round(t.getBoundingClientRect().right)}px, past the popup's edge at ${Math.round(edge)}px, starting "${t.querySelector("th")?.textContent?.trim()}"`);
    });
    expect(overflow, "A table runs past its popup on a phone").toEqual([]);
  });
});

// Popups whose first control is a button (storage: Stock, Move, close) used to
// open with a focus ring on it, because Modal focused it by script. The dialog
// now takes focus instead.
test.describe("popups open cleanly", () => {
  test.use({ storageState: authFile("lab_admin") });
  // Clicking a vial focuses the storage popup itself (see Modal), so Escape
  // once reached the popup and closed it together with the vial card. A tech
  // pressing Escape to dismiss one card lost their place in the grid.
  test("Escape closes the vial card before the storage popup", async ({ page }) => {
    await page.goto("/storage");
    await page.getByText("IVD Kit Fridge", { exact: false }).first().click();
    await page.locator(".modal-overlay .grid-cell.occupied-clickable").first().click();
    await expect(page.locator(".cell-popout.open")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(".cell-popout.open")).toHaveCount(0);
    await expect(page.locator(".modal-overlay"), "Escape closed the whole storage popup").toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.locator(".modal-overlay")).toHaveCount(0);
  });

  test("storage unit popup has no ringed close button", async ({ page }) => {
    await page.goto("/storage");
    await page.getByText("IVD Kit Fridge", { exact: false }).first().click();
    await expect(page.locator(".sv-dismiss").first()).toBeVisible();
    const ringed = await page.evaluate(() => {
      const a = document.activeElement;
      return a && a.matches("button:focus-visible") ? (a.getAttribute("aria-label") || a.textContent || "").trim() : null;
    });
    expect(ringed, "A popup opened with a focus ring on a button").toBeNull();
    expect(await page.evaluate(() => !!document.activeElement?.closest(".modal-overlay")), "Focus should be inside the popup").toBe(true);
  });

  // The camera scanner opens from inside popups such as Receive. There the
  // popup's dark paragraph colour once beat the scanner's light text, so the
  // "Unable to access camera" message was dark on dark red. The test browser
  // has no camera, so the error always shows here.
  test("camera scanner text is light inside a popup", async ({ page }) => {
    await page.goto("/orders");
    // Supplies have no barcode field, so pick a reagent order (counted in vials).
    const receive = page.getByRole("button", { name: "Receive", exact: true });
    await page.getByTestId("order-card").filter({ hasText: "vials", has: receive }).first()
      .getByRole("button", { name: "Receive", exact: true }).click();
    await page.locator(".modal-content").getByRole("button", { name: /Scan/ }).first().click();
    const message = page.locator(".scanner-error, .scanner-hint").first();
    await expect(message).toBeVisible();
    const lightness = await message.evaluate((el) => {
      const [r, g, b] = getComputedStyle(el).color.match(/\d+/g)!.map(Number);
      return (r + g + b) / 3;
    });
    expect(lightness, "Scanner text is too dark to read on the black camera view").toBeGreaterThan(150);
  });

  // A full-width input rule in supply forms once stretched the "No expiry
  // printed" checkbox across the row, so the box floated mid-row away from
  // its label. CS&T beads track lot and expiry, so Receive shows the box.
  test("no-expiry checkbox sits beside its label in supply receive", async ({ page }) => {
    await page.goto("/supplies");
    await page.locator(".supply-card").filter({ hasText: "CS&T beads" }).first()
      .getByRole("button", { name: "Receive", exact: true }).click();
    const box = page.locator(".modal-content .expiry-input-toggle input[type=checkbox]");
    await expect(box).toBeVisible();
    const width = await box.evaluate((el) => el.getBoundingClientRect().width);
    expect(width, "The checkbox is stretched away from its label").toBeLessThan(30);
  });
});

// Report cards once kept the CSV/PDF badges in a column of their own all the
// way down, squeezing each description to three or four words a line on iPad
// and narrower than needed on phones. The description should run under them.
test.describe("report cards", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("descriptions run under the format badges", async ({ page }) => {
    await page.goto("/reports");
    const card = page.locator(".report-card").first();
    await expect(card).toBeVisible();
    const [descRight, badgesRight] = await card.evaluate((el) => [
      el.querySelector(".report-card-desc")!.getBoundingClientRect().right,
      el.querySelector(".report-card-formats")!.getBoundingClientRect().right,
    ]);
    expect(descRight, "The description stops short of the CSV/PDF badges").toBeGreaterThanOrEqual(badgesRight - 1);
  });
});

// On a low-stock card a long order status ("Backordered, arriving ...") once
// pushed the Receive / Mark ordered button onto a line of its own. The action
// should stay on the name line, with the status below it.
test.describe("dashboard low-stock cards", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("the order action stays on the name line", async ({ page }) => {
    await page.goto("/dashboard");
    const titles = page.locator("#dashboard-section-low .dash-card-title:has(.dash-reorder-action)");
    await expect(titles.first()).toBeVisible();
    const offsets = await titles.evaluateAll((els) => els.map((el) => {
      const name = el.getBoundingClientRect();
      const action = el.querySelector(".dash-reorder-action")!.getBoundingClientRect();
      return Math.round(action.top - name.top);
    }));
    for (const offset of offsets) {
      expect(offset, "The order action wrapped below the reagent name").toBeLessThan(8);
    }
  });
});

// Cocktail screens once wrote ingredients as "CD3 - PE" while the rest of
// the app writes "CD3-PE" (antibodyLabel), so the same reagent looked
// different on two screens.
test.describe("reagent names", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("cocktail ingredients use the CD3-PE form", async ({ page }) => {
    await page.goto("/cocktails");
    await page.locator(".cocktail-info-btn").first().click();
    const names = page.locator(".cocktail-info-component .name");
    await expect(names.first()).toBeVisible();
    for (const name of await names.allTextContents()) {
      expect(name, "An ingredient is written with spaces around the dash").not.toMatch(/\S - \S/);
    }
  });
});

// An expired cocktail lot showed "Active" and "Expired" side by side. The
// seeded lot isn't expired, so the API response is backdated here.
test.describe("cocktail lot badges", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("an expired lot doesn't also say Active", async ({ page }) => {
    await page.route("**/cocktails/recipes*", async (route) => {
      const response = await route.fetch();
      const recipes = await response.json();
      for (const recipe of recipes) {
        for (const lot of recipe.lots) lot.expiration_date = "2000-01-01";
      }
      await route.fulfill({ response, json: recipes });
    });
    await page.goto("/cocktails");
    await page.locator(".cocktail-card .inventory-title").first().click();
    const badges = page.locator(".cocktail-lot-badges").filter({ hasText: "Expired" });
    await expect(badges.first()).toBeVisible();
    for (const text of await badges.allTextContents()) {
      expect(text, "An expired lot is also labeled Active").not.toContain("Active");
    }
  });
});

// On phones the menu button floats over the page. Scrolled content once slid
// under it and showed around it (Denny's super admin Labs list). A solid
// strip behind the button now hides content as it scrolls past.
test.describe("phone menu strip", () => {
  test.use({ storageState: authFile("lab_admin") });
  test("scrolled content doesn't show beside the menu button", async ({ page }) => {
    await page.goto("/inventory");
    await expect(page.locator(".hamburger-btn")).toBeVisible();
    await page.evaluate(() => window.scrollTo(0, 300));
    const beside = await page.evaluate(() => {
      const btn = document.querySelector(".hamburger-btn")!.getBoundingClientRect();
      const hit = document.elementFromPoint(btn.right + 40, btn.top + btn.height / 2);
      return hit?.closest(".main-content") ? hit.className || hit.tagName : null;
    });
    expect(beside, "Page content shows beside the menu button after scrolling").toBeNull();
  });

  // The dashboard, scan and search open a reagent with ?antibodyId, which
  // scrolls its card to the top. It must stop below the strip, not under it.
  test("a deep-linked reagent card starts below the strip", async ({ page }) => {
    await page.goto("/inventory");
    const kit = page.locator(".inventory-card[data-antibody-id]").filter({ hasText: "6-Color TBNK" }).first();
    const id = await kit.getAttribute("data-antibody-id");
    await page.goto(`/inventory?antibodyId=${id}`);
    const card = page.locator(`.inventory-card[data-antibody-id="${id}"]`);
    await expect(card).toHaveClass(/expanded/);
    // The scroll is smooth; wait for it to come to rest before measuring.
    await expect.poll(async () => {
      const a = await page.evaluate(() => window.scrollY);
      await page.waitForTimeout(150);
      return a === (await page.evaluate(() => window.scrollY)) && a > 0;
    }).toBe(true);
    const [top, strip] = await card.evaluate((el) => [
      el.getBoundingClientRect().top,
      document.querySelector(".hamburger-btn")!.getBoundingClientRect().bottom,
    ]);
    expect(top, "The reagent card's top is hidden under the menu strip").toBeGreaterThanOrEqual(strip - 1);
  });
});

// On a phone the legal pages used to put pages of text in a ~425px box that
// scrolled on its own inside a fixed-height card. The page itself scrolls now.
test.describe("legal pages", () => {
  for (const screen of ["terms", "privacy"]) {
    test(`${screen} scrolls as a page, not in an inner box`, async ({ page }) => {
      await page.goto(`/${screen}`);
      await expect(page.locator(".terms-content h2").first()).toBeVisible();
      const [inner, outer] = await page.locator(".terms-content").evaluate((el) => [
        el.scrollHeight - el.clientHeight,
        document.documentElement.scrollHeight - window.innerHeight,
      ]);
      expect(inner, "The legal text scrolls inside its own box").toBeLessThanOrEqual(1);
      expect(outer, "The page doesn't scroll").toBeGreaterThan(0);
    });

    // The support email link once fell back to the browser's dark blue on the
    // dark card. Light text on that card needs a high relative luminance.
    test(`${screen} links are readable on the dark card`, async ({ page }) => {
      await page.goto(`/${screen}`);
      const link = page.locator(".terms-content a").first();
      await expect(link).toBeAttached();
      const luminance = await link.evaluate((el) => {
        const [r, g, b] = getComputedStyle(el).color.match(/\d+(\.\d+)?/g)!.slice(0, 3).map(Number)
          .map((c) => (c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
      });
      expect(luminance, "The link colour is too dark for the dark legal card").toBeGreaterThan(0.3);
    });
  }
});

// Card grids fade in with a staggered animation. When the cards started at
// opacity 0 and relied on the animation to show them, switching animations off
// (as screens.spec does) left Reagents, Storage and Cocktails blank, and the
// screenshot comparison photographed empty pages for months.
test.describe("cards show with animations off", () => {
  test.use({ storageState: authFile("lab_admin") });
  for (const screen of ["inventory", "storage", "cocktails", "dashboard"]) {
    test(screen, async ({ page }) => {
      await page.addInitScript(() => {
        const style = document.createElement("style");
        style.textContent = "*,*::before,*::after{animation:none!important}";
        document.addEventListener("DOMContentLoaded", () => document.head.appendChild(style));
      });
      await page.goto(`/${screen}`);
      await page.waitForLoadState("networkidle");
      await expect(page.locator(".stagger-reveal > *").first()).toBeAttached();
      const hidden = await page.locator(".stagger-reveal > *").evaluateAll((els) =>
        els.filter((el) => getComputedStyle(el).opacity === "0").length);
      expect(hidden, "Cards left invisible when animations are off").toBe(0);
    });
  }
});
