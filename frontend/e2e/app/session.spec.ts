import { APP_CODE, PASSWORD } from "../support/fake-api";
import { expect, test } from "./fixtures";

// Signing in and keeping the session, in a real browser against the fake API (D91).

test("sign in with the code step", async ({ page, api, allow401 }) => {
  allow401();
  api.user.two_factor_enabled = true;
  await page.goto("/sign-in?next=%2Fsettings%2Fsecurity");
  await page.getByLabel("Email").fill(api.user.email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  await expect(page).toHaveURL(/\/sign-in\/code/);
  await page.getByLabel("Code").fill(APP_CODE);
  const remember = page.getByRole("checkbox", { name: "Remember this device for 30 days" });
  await expect(remember).not.toBeChecked(); // only when asked for (D252)
  await remember.check();
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
  // The older address leads to its card, which has the keyboard focus (D235).
  await expect(page).toHaveURL(/\/settings\/security$/);
  await expect(page.getByRole("region", { name: "Two-factor authentication" })).toBeFocused();

  await page.getByRole("button", { name: "Forget all devices" }).click();
  await expect(page.getByText("All devices are forgotten.")).toBeVisible();
  expect(api.rememberedDevices).toBe(0);
});

test("two tabs with an expired access token send exactly one refresh (D32)", async ({
  page,
  context,
  api,
  allow401,
}) => {
  allow401(); // the 401s before the refresh
  api.signIn();
  api.refreshDelay = 500; // long enough for both tabs' 401s to arrive while it runs

  const second = await context.newPage();
  for (const tab of [page, second]) {
    await tab.goto("/");
    await expect(tab.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
  }

  // Each tab reported its opening (D251), so no request is under way when the token expires.
  await expect.poll(() => api.count("POST /auth/activity")).toBe(2);
  api.expireAccessToken();
  // Each tab asks GET /auth/me and the dashboard's lists again: several 401s across two tabs.
  await Promise.all([page.reload(), second.reload()]);
  for (const tab of [page, second]) {
    await expect(tab.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
    await expect(tab.getByText("No analyses yet.")).toBeVisible();
  }

  expect(api.count("POST /auth/refresh")).toBe(1);
  expect(api.signedIn).toBe(true); // a second refresh would have ended the session
});

test("control: without the shared lock, two tabs would send two refreshes and lose the session", async ({
  page,
  context,
  api,
  allow401,
}) => {
  // Shows the fake catches the race the lock prevents: navigator.locks is hidden in both tabs
  // and each has its own storage, so neither knows of the other's refresh.
  allow401();
  await context.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, "locks", { get: () => undefined, configurable: true });
    Object.defineProperty(window, "localStorage", { get: () => undefined, configurable: true });
  });
  api.signIn();
  api.refreshDelay = 500;
  const second = await context.newPage();
  for (const tab of [page, second]) {
    await tab.goto("/");
    await expect(tab.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
  }

  // Each tab reported its opening (D251), so no request is under way when the token expires.
  await expect.poll(() => api.count("POST /auth/activity")).toBe(2);
  api.expireAccessToken();
  await Promise.all([page.reload(), second.reload()]);
  await expect.poll(() => api.count("POST /auth/refresh")).toBeGreaterThanOrEqual(2);
  await expect.poll(() => api.signedIn).toBe(false);
  // The tab whose refresh was refused is sent to sign-in.
  await expect
    .poll(async () => [page, second].some((tab) => /\/sign-in/.test(tab.url())))
    .toBe(true);
});
