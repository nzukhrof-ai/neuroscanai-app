import { APP_CODE, madeUpAccounts, madeUpLog, PASSWORD, type FakeApi } from "../support/fake-api";
import { expect, test } from "./fixtures";

function asAdmin(api: FakeApi) {
  api.signIn({ email: "admin@example.com", role: "admin", two_factor_enabled: true });
  api.accounts = madeUpAccounts();
  api.log = madeUpLog(api.accounts);
}

test("an admin finds an account, resets its two-factor and reads its log", async ({ page, api, allow401 }) => {
  allow401(); // a wrong password, on purpose
  asAdmin(api);
  await page.goto("/");
  await page.getByRole("link", { name: "Admin", exact: true }).click();
  await expect(page.getByRole("row")).toHaveCount(8);

  await page.getByLabel("Email").fill("ahmed");
  await page.keyboard.press("Enter");
  await expect(page.getByRole("row")).toHaveCount(2);

  await page.getByRole("button", { name: "Reset two-factor for s.ahmed@example.com" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Current password").fill("wrong");
  await dialog.getByLabel("Code").fill(APP_CODE);
  await dialog.getByRole("button", { name: "Reset two-factor" }).click();
  await expect(dialog.getByText("Password is incorrect.")).toBeVisible();
  await dialog.getByLabel("Current password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Reset two-factor" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Two-factor authentication is off for s.ahmed@example.com.")).toBeVisible();

  await page.getByRole("link", { name: "Log of s.ahmed@example.com" }).click();
  await expect(page.getByText("Only entries about s.ahmed@example.com")).toBeVisible();
  await expect(page.getByRole("row")).toHaveCount(13);
  await page.getByLabel("Events").selectOption("scan");
  await expect(page).toHaveURL(/group=scan&user=/);
  await expect(page.getByRole("row")).toHaveCount(5);
});

test("verify the log", async ({ page, api }) => {
  asAdmin(api);
  await page.goto("/admin/audit");
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("Audit log");
  await page.getByRole("button", { name: "Verify log" }).click();
  await expect(page.getByText(/The chain is intact. 1284 entries checked/)).toBeVisible();
  // The longest lines (times per step) wrap instead of running off the page.
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("other roles get one line, and nothing is asked of the API", async ({ page, api }) => {
  api.signIn();
  for (const address of ["/admin", "/admin/audit"]) {
    await page.goto(address);
    await expect(page.getByText("This page is for administrators.")).toBeVisible();
  }
  expect(api.calls.filter((call) => call.includes("/auth/admin"))).toEqual([]);
});
