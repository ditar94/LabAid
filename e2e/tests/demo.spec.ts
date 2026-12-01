/** The public "try a demo" flow a prospect uses from the landing page. */
import { test, expect, uniqueId } from "./fixtures";

test("requesting a demo assigns a demo lab or waitlists", async ({ page, request }) => {
  test.skip(process.env.SMOKE_SKIP_DEMO === "1", "SMOKE_SKIP_DEMO=1");

  const res = await request.post("/api/demo/try", {
    data: { email: `smoke+demo-${uniqueId()}@example.com`, source: "smoke_test" },
  });
  expect(res.status(), await res.text()).toBe(200);
  const body = await res.json();

  if (body.status === "waitlisted") {
    // Every demo slot is in use. That is a capacity state, not a code defect.
    test.info().annotations.push({ type: "demo", description: `waitlisted: ${body.message}` });
    return;
  }

  expect(body.status).toBe("assigned");
  expect(body.login_link, "an assigned demo must include a login link").toBeTruthy();
  if (!body.auto_login) {
    test.info().annotations.push({ type: "demo", description: "auto_login is off; opened the emailed link directly" });
  }

  await page.goto(body.login_link);
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Dashboard" })).toBeVisible();
});
