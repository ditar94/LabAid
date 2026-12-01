/** Sign-up and two-step login through the real UI. */
import { test, expect } from "./fixtures";

test("a new lab can sign up, then log in with email and password", async ({ browser, lab }, testInfo) => {
  // The `lab` fixture has already signed up through /signup and reached the
  // dashboard. Log in again from a fresh browser to cover the login form.
  const context = await browser.newContext({ baseURL: testInfo.project.use.baseURL });
  const page = await context.newPage();

  await page.goto("/login");
  await page.getByLabel("Email").fill(lab.account.email);
  await page.getByRole("button", { name: "Continue" }).click();
  await page.getByLabel("Password").fill(lab.account.password);
  await page.getByRole("button", { name: "Sign In" }).click();

  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
  await context.close();
});
