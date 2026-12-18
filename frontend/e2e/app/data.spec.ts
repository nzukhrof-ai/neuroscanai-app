import { readFileSync } from "node:fs";

import { expect, test } from "./fixtures";
import { APP_CODE, PASSWORD } from "../support/fake-api";

test("settings lead to the download of your data", async ({ page, api, allow401 }) => {
  allow401(); // a wrong password, on purpose
  api.signIn();
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Your data/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Your data" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Your data");

  await page.getByRole("button", { name: "Download my data" }).click();
  const dialog = page.getByRole("dialog", { name: "Download your data" });
  await dialog.getByLabel("Current password").fill("not the password");
  await dialog.getByRole("button", { name: "Download", exact: true }).click();
  await expect(dialog.getByText("Password is incorrect.")).toBeVisible();

  await dialog.getByLabel("Current password").fill(PASSWORD);
  const saved = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "Download", exact: true }).click();
  const file = await saved;
  expect(file.suggestedFilename()).toMatch(/^neuroscanai-data-\d{4}-\d\d-\d\d\.zip$/);
  expect(readFileSync(await file.path()).equals(api.dataZip)).toBe(true);
  await expect(page.getByRole("status").filter({ hasText: "handed to your browser" })).toBeVisible();
});

test("deleting the account signs out every tab, and the account is gone", async ({ page, api, allow401 }) => {
  allow401(); // signed out afterwards
  api.signIn({ two_factor_enabled: true });
  const other = await page.context().newPage();
  await other.goto("/history");
  await expect(other.getByRole("heading", { level: 1, name: "History" })).toBeVisible();

  await page.goto("/settings/data");
  await page.getByRole("button", { name: "Delete my account" }).click();
  const dialog = page.getByRole("dialog", { name: "Delete your account?" });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  expect(api.count("POST /auth/me/delete")).toBe(0);

  await page.getByRole("button", { name: "Delete my account" }).click();
  await dialog.getByLabel("Current password").fill(PASSWORD);
  await dialog.getByLabel("Code").fill(APP_CODE);
  await dialog.getByRole("checkbox").check();
  await dialog.getByRole("button", { name: "Delete my account" }).click();

  await expect(page).toHaveURL(/\/sign-in\?reason=account_deleted$/);
  await expect(page.getByText("Your account was deleted, with its scans, results and reports.")).toBeVisible();
  await expect(other).toHaveURL(/\/sign-in/);

  await page.getByLabel("Email").fill(api.user.email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
});
