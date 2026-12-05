/** Adding an antibody and a lot from the Reagents page. */
import { test, expect, uniqueId } from "./fixtures";

test("an antibody and a lot can be added and appear in inventory", async ({ labPage: page }) => {
  // The app upper-cases targets and drops punctuation, so use a value that
  // survives normalization unchanged and can be matched exactly.
  const id = uniqueId().replace(/[^a-z0-9]/gi, "").toUpperCase();
  const target = `SMK${id}`;
  const fluorochrome = `SMOKE${id}`;
  const lotNumber = `LOT${id}`;

  await page.goto("/inventory");
  // "Antibody" until the Reagent wording reaches staging; drop it after.
  await page.getByRole("button", { name: /^\+ New (Antibody|Reagent)$/ }).click();

  const abDialog = page.getByRole("dialog", { name: /^New (antibody|reagent)$/ });
  await abDialog
    .getByRole("combobox")
    .filter({ has: page.getByRole("option", { name: "Select Designation" }) })
    .selectOption("ruo");
  await abDialog.getByPlaceholder("Target (e.g., CD3)").fill(target);
  await abDialog
    .getByRole("combobox")
    .filter({ has: page.getByRole("option", { name: "Select Fluorochrome" }) })
    .selectOption({ label: "+ New Fluorochrome" });
  await abDialog.getByPlaceholder("e.g., FITC").fill(fluorochrome);
  await abDialog.getByRole("button", { name: /^Create (Antibody|Reagent)$/ }).click();
  await expect(abDialog).toBeHidden();

  // Expanding the antibody's card reveals its lots and the New Lot button.
  await page.getByText(target, { exact: true }).click();
  await page.getByRole("button", { name: "+ New Lot" }).click();

  const lotDialog = page.getByRole("dialog", { name: "New lot" });
  await lotDialog.getByPlaceholder("e.g., 12345").fill(lotNumber);
  await lotDialog.getByRole("spinbutton").fill("2");
  // A new lot needs an expiration date unless none is printed on the vial.
  await lotDialog.getByLabel("No expiry printed").check();
  await lotDialog.getByRole("button", { name: "Create Lot" }).click();
  await expect(lotDialog).toBeHidden();
  await expect(page.getByText("Lot created.")).toBeVisible();

  // Reload so the check reads what the server stored, not local state.
  await page.reload();
  await page.getByText(target, { exact: true }).click();
  // Desktop lists lots in a table and phones as cards, so match the text.
  await expect(page.getByText(lotNumber).first()).toBeVisible();
});
