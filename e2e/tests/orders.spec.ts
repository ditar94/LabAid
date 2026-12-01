/** Requesting a reagent order and cancelling it from the Orders page. */
import { test, expect, uniqueId } from "./fixtures";

test("an order can be created, listed and cancelled", async ({ labPage: page }) => {
  const item = `Smoke reagent ${uniqueId()}`;

  await page.goto("/orders");
  await page.getByRole("button", { name: "+ New Order" }).click();

  const form = page.getByRole("dialog", { name: "New order" });
  await form.getByLabel("Item is not in inventory yet").check();
  await form.getByLabel("Item", { exact: true }).fill(item);
  await form.getByRole("button", { name: "Request Order" }).click();
  await expect(form).toBeHidden();

  const card = page.getByTestId("order-card").filter({ hasText: item });
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "Cancel order" }).click();

  const cancel = page.getByRole("dialog", { name: "Cancel Order" });
  await cancel.getByLabel("Reason (optional)").fill("Smoke test");
  await cancel.getByRole("button", { name: "Cancel Order" }).click();
  await expect(cancel).toBeHidden();

  // A cancelled order leaves the Open tab and shows as Cancelled under All.
  await expect(card).toBeHidden();
  await page.getByRole("tab", { name: "All" }).click();
  await expect(card).toContainText("Cancelled");
});
