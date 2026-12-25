import { expect, test } from "@playwright/test";

test("a person writes a note, sees it, and finds it in the list", async ({ page }) => {
  const title = `Smoke ${Date.now()}`;
  await page.goto("/notes/new");
  await page.getByLabel("Title").fill(title);
  await page.getByLabel("Note").fill("Written by the smoke test. More text.");
  await page.getByRole("button", { name: "Save note" }).click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Notes" }).click();
  await expect(page.getByRole("link", { name: title })).toBeVisible();
  await page.goto("/no-such-page");
  await expect(page.getByText("Page not found")).toBeVisible();
});
