/**
 * Vial detail cards on a storage grid stay on screen and on top.
 *
 * A narrow grid inside the storage modal once clipped the card at its edges,
 * and on phones the card opened under the modal. This fills a small unit
 * with a long-named kit and opens the card for each corner vial.
 */
import { test, expect, uniqueId } from "./fixtures";

test("vial cards at the grid's edges stay inside the screen", async ({ labPage: page }, testInfo) => {
  const id = uniqueId();
  const unitName = `Kit Fridge ${id}`;

  // Set up through the API (the signed-in page's cookies), since the screens
  // that add reagents and lots are covered by inventory.spec.ts.
  const post = async (url: string, data: object) => {
    const res = await page.request.post(url, { data });
    expect(res.ok(), `${url}: ${await res.text()}`).toBeTruthy();
    return res.json();
  };
  const unit = await post("/api/storage/units", { name: unitName, rows: 3, cols: 4 });
  const kit = await post("/api/antibodies/", {
    designation: "ivd",
    short_code: "MT4",
    name: `Multitest CD3/CD8/CD45/CD4 long kit name ${id}`,
  });
  const lot = await post("/api/lots/", { antibody_id: kit.id, lot_number: `K${id}`, no_expiration_date: true });
  await post("/api/vials/receive", { lot_id: lot.id, quantity: 12, storage_unit_id: unit.id });

  // A short desktop window puts the grid near the bottom edge, where a card
  // that grows when opened (close button, actions) must move up to fit.
  if (!testInfo.project.use.isMobile) await page.setViewportSize({ width: 1280, height: 480 });
  await page.goto("/storage");
  await page.getByText(unitName).click();
  const dialog = page.getByRole("dialog");
  const cells = dialog.locator(".grid-cell.occupied-clickable");
  await expect(cells).toHaveCount(12);

  for (const corner of [0, 3, 8, 11]) {
    // Hover first, as a mouse user would: the preview card then grows when opened.
    if (!testInfo.project.use.isMobile) await cells.nth(corner).hover();
    await cells.nth(corner).click();
    const card = page.locator(".cell-popout");
    await expect(card).toBeVisible();
    await expect(card.getByText(kit.name)).toBeVisible();
    const placement = () => card.evaluate((el) => {
      const r = el.getBoundingClientRect();
      const onScreen = r.left >= 0 && r.top >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight;
      const top = document.elementFromPoint(r.left + r.width / 2, r.top + 10);
      return { onScreen, onTop: !!top && el.contains(top) };
    });
    await expect.poll(placement, { message: `vial ${corner + 1}` }).toEqual({ onScreen: true, onTop: true });
    await card.getByRole("button", { name: "Close" }).click();
    // On desktop, hovering a vial previews its card, so move off the grid.
    await page.mouse.move(0, 0);
    await expect(card).toBeHidden();
  }
});
