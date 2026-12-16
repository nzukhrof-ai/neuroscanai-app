import { readFileSync } from "node:fs";

import { expect, test } from "./fixtures";

test("settings lead to the download of your data", async ({ page, api }) => {
  api.signIn();
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Your data/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Your data" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Your data");

  const saved = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download my data" }).click();
  const file = await saved;
  expect(file.suggestedFilename()).toMatch(/^neuroscanai-data-\d{4}-\d\d-\d\d\.zip$/);
  expect(readFileSync(await file.path()).equals(api.dataZip)).toBe(true);
  await expect(page.getByRole("status").filter({ hasText: "handed to your browser" })).toBeVisible();
});
