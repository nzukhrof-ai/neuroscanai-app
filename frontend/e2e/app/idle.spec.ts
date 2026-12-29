import { expect, test } from "./fixtures";

// Signing out after 30 minutes without activity (D251), with the browser's clock moved forward.

test("warns at 28 minutes, stays on request, and signs out at 30", async ({ page, api, allow401 }) => {
  allow401();
  await page.clock.install();
  api.signIn();
  await page.goto("/history");
  await expect(page.getByRole("heading", { level: 1, name: "History" })).toBeVisible();

  const warning = page.getByRole("alertdialog", { name: "You'll be signed out in 2 minutes" });
  await page.clock.runFor("27:50");
  await expect(warning).toBeHidden();
  await page.clock.runFor("00:15");
  await expect(warning).toBeVisible();
  await page.getByRole("button", { name: "Stay signed in" }).click();
  await expect(warning).toBeHidden();
  expect(api.count("POST /auth/logout")).toBe(0);

  await page.clock.runFor("30:05");
  await expect(page).toHaveURL(/\/sign-in\?.*reason=idle/);
  await expect(page.getByText("You were signed out after 30 minutes without activity.")).toBeVisible();
  expect(api.count("POST /auth/logout")).toBe(1);
  expect(api.signedIn).toBe(false);
});
