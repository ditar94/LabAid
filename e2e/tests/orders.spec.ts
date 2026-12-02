/** Requesting a reagent order and cancelling it from the Orders page. */
import { test, expect, uniqueId } from "./fixtures";

test("an order can be created, listed and cancelled", async ({ labPage: page }) => {
  // The app upper-cases targets and drops punctuation, so use a value that
  // survives normalization unchanged and can be matched exactly.
  const id = uniqueId().replace(/[^a-z0-9]/gi, "").toUpperCase();
  const item = `ORD${id}`;

  await page.goto("/orders");
  await page.getByRole("button", { name: "+ New Order" }).click();

  // A reagent the lab doesn't stock yet is added to inventory with the order.
  const form = page.getByRole("dialog", { name: "New order" });
  await form.getByRole("button", { name: "+ New reagent (not in inventory yet)" }).click();
  await form
    .getByRole("combobox")
    .filter({ has: page.getByRole("option", { name: "Select Designation" }) })
    .selectOption("ruo");
  await form.getByPlaceholder("Target (e.g., CD3)").fill(item);
  await form
    .getByRole("combobox")
    .filter({ has: page.getByRole("option", { name: "Select Fluorochrome" }) })
    .selectOption({ label: "+ New Fluorochrome" });
  await form.getByPlaceholder("e.g., FITC").fill(`FL${id}`);
  // An admin can record an order as already placed; this one is only a request.
  await form.getByLabel("Not yet, add it to the list to order").check();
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
