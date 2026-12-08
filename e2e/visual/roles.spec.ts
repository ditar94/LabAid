/**
 * What each role can see and press, checked in the browser.
 *
 * The API refuses anything a role may not do (backend/tests/test_role_matrix.py
 * pins that), but a button the API will refuse is still a bug: the person
 * presses it and gets an error. These checks sign in as each seeded role and
 * assert which menu items and action buttons show on every screen, including
 * screens a role can only reach by typing the URL.
 *
 * run.sh runs this file on its own (VISUAL_SUITE=roles) against the PR build
 * before the screenshot comparison, on bench desktop Chromium only: which
 * buttons a role gets doesn't depend on the device. A failure here fails the
 * check outright; the visual-change-reviewed label can't wave it through.
 */
import { test, expect, type Page } from "@playwright/test";
import { ROLES, authFile, type Role } from "./roles";

const RANK: Record<Role, number> = { read_only: 0, tech: 1, supervisor: 2, lab_admin: 3 };

/** The lowest role that should see the control; every role below it must not. */
type MinRole = Role;

const MENU: [string, MinRole][] = [
  ["Dashboard", "read_only"],
  ["Reagents", "read_only"],
  ["Orders", "read_only"],
  ["Reports", "read_only"],
  ["Users", "supervisor"],
  ["Support", "read_only"],
  ["Fluorochromes", "supervisor"],
  ["Billing", "lab_admin"],
  ["Settings", "lab_admin"],
];

/** [screen, button name, lowest role that gets it]. Names match exactly. */
const BUTTONS: [string, string, MinRole][] = [
  ["dashboard", "Receive", "tech"],
  ["dashboard", "Mark ordered", "supervisor"],
  ["inventory", "Enter counts", "tech"],
  ["inventory", "+ New Reagent", "supervisor"],
  ["inventory/count", "Review and save", "tech"],
  ["scan-search", "Receive", "tech"],
  ["storage", "+ New Storage Unit", "supervisor"],
  ["cocktails", "+ New", "supervisor"],
  ["orders", "+ New Order", "tech"],
  ["orders", "Receive", "tech"],
  ["orders", "Approve", "supervisor"],
  ["orders", "Reject", "supervisor"],
  ["orders", "Mark ordered", "supervisor"],
  ["orders", "Purchasing list", "supervisor"],
  ["orders", "Order history", "supervisor"],
  ["supplies", "Receive", "tech"],
  ["supplies", "Enter counts", "tech"],
  ["supplies", "+ New Supply", "supervisor"],
  ["supplies", "Import from spreadsheet", "supervisor"],
  ["supplies/count", "Save counts", "tech"],
  ["fluorochromes", "+ New Fluorochrome", "supervisor"],
  ["users", "+ New User", "lab_admin"],
  ["users", "Deactivate", "lab_admin"],
  ["settings", "Download", "lab_admin"],
  ["billing", "Manage Billing", "lab_admin"],
];

/** Screens a role can open by URL that show a notice instead of their content. */
const NOTICES: [string, string, MinRole][] = [
  ["users", "The user list is only available to supervisors and lab admins.", "supervisor"],
  ["billing", "Billing is only available to lab admins.", "lab_admin"],
  ["settings", "Settings are only available to lab admins.", "lab_admin"],
];

/**
 * Go to a screen and wait until its heading shows, so the role check runs on the finished
 * page, not a loading one.
 */
async function open(page: Page, screen: string): Promise<void> {
  await page.goto(`/${screen}`);
  await page.waitForLoadState("networkidle");
  await expect(page.locator("main h1").first()).toBeVisible();
}

for (const role of ROLES) {
  const allowed = (min: MinRole) => RANK[role] >= RANK[min];

  test.describe(role, () => {
    test.use({ storageState: authFile(role) });

    test("menu", async ({ page }) => {
      await open(page, "dashboard");
      const menu = page.locator("nav.sidebar");
      for (const [item, min] of MENU) {
        // Orders carries a count badge for approvers ("Orders 2"), so match the start.
        const link = menu.getByRole("link", { name: new RegExp(`^${item}\\b`) });
        if (allowed(min)) await expect(link, `${item} for ${role}`).toBeVisible();
        else await expect(link, `${item} for ${role}`).toHaveCount(0);
      }
    });

    for (const screen of [...new Set(BUTTONS.map(([s]) => s))]) {
      test(`buttons on ${screen}`, async ({ page }) => {
        await open(page, screen);
        const main = page.locator("main");
        for (const [s, name, min] of BUTTONS) {
          if (s !== screen) continue;
          const button = main.getByRole("button", { name, exact: true });
          if (allowed(min)) await expect(button.first(), `${name} for ${role}`).toBeVisible();
          else await expect(button, `${name} for ${role}`).toHaveCount(0);
        }
      });
    }

    for (const [screen, notice, min] of NOTICES) {
      test(`notice on ${screen}`, async ({ page }) => {
        await open(page, screen);
        const text = page.getByText(notice, { exact: true });
        if (allowed(min)) await expect(text).toHaveCount(0);
        else await expect(text).toBeVisible();
      });
    }

    // Everyone gets the App Guide; only supervisors and admins file tickets.
    test("support tabs", async ({ page }) => {
      await open(page, "tickets");
      await expect(page.getByRole("tab", { name: "App Guide" })).toBeVisible();
      const tickets = page.getByRole("tab", { name: "Tickets" });
      if (allowed("supervisor")) await expect(tickets).toBeVisible();
      else await expect(tickets).toHaveCount(0);
    });

    // Report cards only some roles get: spend shows prices and budget totals.
    test("reports", async ({ page }) => {
      await open(page, "reports");
      for (const [title, min] of [["Admin Activity", "lab_admin"], ["Spend", "supervisor"]] as const) {
        const card = page.getByText(title, { exact: true });
        if (allowed(min)) await expect(card, `${title} for ${role}`).toBeVisible();
        else await expect(card, `${title} for ${role}`).toHaveCount(0);
      }
    });

    // Managing LabAid's own staff is for super admins only, whatever the lab role.
    test("super admins screen", async ({ page }) => {
      await open(page, "super-admins");
      await expect(page.locator("nav.sidebar").getByRole("link", { name: "Super Admins" })).toHaveCount(0);
      await expect(page.getByText("This page is only available to LabAid super admins.", { exact: true })).toBeVisible();
      await expect(page.locator("main").getByRole("button", { name: "+ Invite Super Admin" })).toHaveCount(0);
    });
  });
}

// A lab admin may change a fellow admin's role or deactivate them, but not
// change their email or reset their password (that would hand over their
// login), so the Users page offers only the first two.
test.describe("lab_admin managing a fellow admin", () => {
  test.use({ storageState: authFile("lab_admin") });

  test("role and deactivate, but no login controls", async ({ page }) => {
    await open(page, "users");
    const row = page.locator("main tr", { hasText: "admin2@visuallab.io" });
    await expect(row.getByRole("combobox")).toBeVisible();
    await expect(row.getByRole("button", { name: "Deactivate" })).toBeVisible();
    await expect(row.getByRole("button", { name: "Reset Password" })).toHaveCount(0);
    await expect(row.getByRole("button", { name: "Edit" })).toHaveCount(0);

    const techRow = page.locator("main tr", { hasText: "tech@visuallab.io" });
    await expect(techRow.getByRole("button", { name: "Reset Password" })).toBeVisible();
    await expect(techRow.getByRole("button", { name: "Edit" })).toBeVisible();
  });
});
