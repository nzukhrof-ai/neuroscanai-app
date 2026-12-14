import { expect, test, type Page } from "@playwright/test";
import path from "node:path";

// Screenshots for the owner's design review (docs/progress.md, M4 agreed answer 5):
// the dashboard and one placeholder page, light and dark, at desktop width.
// Run with the app up through Caddy:  npm run screenshots
//
// Only GET /auth/me (a synthetic clinician) and GET /scans/analyzer are answered here, so no real
// account is needed; the pages themselves, their CSP and headers come from the real server.

const OUT = path.resolve(__dirname, "..", "..", "docs", "screenshots");

const USER = {
  id: "00000000-0000-4000-8000-000000000001",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};

async function signedIn(page: Page, theme: "light" | "dark") {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));

  await page.context().addCookies([
    {
      name: "__Host-ns_theme",
      value: theme,
      url: test.info().project.use.baseURL!,
      secure: true,
      sameSite: "Strict",
    },
  ]);
  await page.route("**/auth/me", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(USER) }),
  );
  // Signed-in calls need a real session, so this one is answered too, as the API does today.
  await page.route("**/scans/analyzer", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ name: "mock-1", mock: true }),
    }),
  );
  return errors;
}

async function settle(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  await expect(page.getByRole("button", { name: "Account menu" })).toBeVisible();
}

for (const theme of ["light", "dark"] as const) {
  test(`dashboard, ${theme}`, async ({ page }) => {
    const errors = await signedIn(page, theme);
    await page.goto("/");
    await settle(page);
    await expect(page.getByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
    await expect(page.getByText(/test model \(mock-1\)/)).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
    await page.screenshot({ path: path.join(OUT, `dashboard-${theme}.png`) });
    expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
  });

  test(`placeholder page (history), ${theme}`, async ({ page }) => {
    const errors = await signedIn(page, theme);
    await page.goto("/history");
    await settle(page);
    await expect(page.getByRole("heading", { level: 1, name: "History" })).toBeVisible();
    await page.screenshot({ path: path.join(OUT, `placeholder-history-${theme}.png`) });
    expect(errors).toEqual([]);
  });
}

test("account menu open, light", async ({ page }) => {
  const errors = await signedIn(page, "light");
  await page.goto("/");
  await settle(page);
  await page.getByRole("button", { name: "Account menu" }).click();
  await expect(page.getByRole("menu")).toBeVisible();
  await page.screenshot({ path: path.join(OUT, "account-menu-light.png") });

  // The confirmation dialog uses the same scroll lock; open it, then cancel (nothing is sent).
  await page.getByRole("menuitem", { name: "Sign out of all devices" }).click();
  const dialog = page.getByRole("dialog", { name: "Sign out of all devices?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});
