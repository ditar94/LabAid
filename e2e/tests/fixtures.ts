/**
 * Shared fixtures for the smoke suite.
 *
 * `lab` signs up a brand-new lab through the real signup UI once per worker,
 * so the suite needs no stored credentials and never touches another lab's
 * data. `labPage` is a page already signed in to that lab.
 */
import { randomBytes } from "node:crypto";
import { test as base, expect, type BrowserContext, type Page } from "@playwright/test";

export interface Account {
  email: string;
  password: string;
  fullName: string;
  labName: string;
}

interface SignedUpLab {
  account: Account;
  storageState: Awaited<ReturnType<BrowserContext["storageState"]>>;
}

/** A short id that is unique per run, for emails, lab names and records. */
export function uniqueId(): string {
  return `${Date.now()}-${randomBytes(3).toString("hex")}`;
}

/**
 * A fresh sign-up account for one test, unique per run so reruns against staging never collide
 * with an earlier lab or email.
 */
function newAccount(): Account {
  const id = uniqueId();
  return {
    email: `smoke+${id}@example.com`,
    // Meets _validate_password: 10+ characters with upper, lower and a digit.
    password: `Smoke-${randomBytes(12).toString("hex")}-A1`,
    fullName: "Smoke Test",
    labName: `Smoke Lab ${id}`,
  };
}

/** Signs up through /signup, skips the first-login wizard and lands on the dashboard. */
async function signUp(page: Page, account: Account): Promise<void> {
  await page.goto("/signup");
  await page.getByLabel("Full name").fill(account.fullName);
  await page.getByLabel("Email").fill(account.email);
  await page.getByLabel("Lab name").fill(account.labName);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password", { exact: true }).fill(account.password);
  await page.getByLabel("Confirm password").fill(account.password);
  await page.getByRole("button", { name: "Create Lab" }).click();

  // New lab admins are sent to the setup wizard before anything else.
  await page.getByRole("button", { name: "Skip setup" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
}

export const test = base.extend<{ labPage: Page }, { lab: SignedUpLab }>({
  lab: [
    async ({ browser }, use, workerInfo) => {
      // A failed test restarts the worker, which signs up again. Signup allows
      // 3 per minute per IP, so space later signups out to stay under it.
      if (workerInfo.workerIndex > 0) await new Promise((resolve) => setTimeout(resolve, 21_000));
      const account = newAccount();
      const context = await browser.newContext({ baseURL: workerInfo.project.use.baseURL });
      await signUp(await context.newPage(), account);
      const storageState = await context.storageState();
      await context.close();
      await use({ account, storageState });
    },
    { scope: "worker" },
  ],
  labPage: async ({ browser, lab }, use, testInfo) => {
    const context = await browser.newContext({
      baseURL: testInfo.project.use.baseURL,
      storageState: lab.storageState,
    });
    await use(await context.newPage());
    await context.close();
  },
});

export { expect };
