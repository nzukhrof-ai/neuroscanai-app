import { expect, request, test, type Page } from "@playwright/test";

// The whole account flow against the real API and Mailpit, in a real browser:
// sign up, confirm from the email, sign in, sign out, forgot password, reset from the email,
// sign in with the new password. Creates a synthetic account (e2e-<time>@example.com) in the
// development database, so it runs only when asked:  E2E_LIVE=1 npx playwright test live-auth
// (with the API, the worker not needed, Caddy, Next.js and Mailpit running).

const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:8025";

test.skip(!process.env.E2E_LIVE, "live check: set E2E_LIVE=1 to run against the real API and Mailpit");

// One fixed pattern per kind of email link (no pattern is built from a variable).
const LINK_PATTERNS = {
  "/verify-email": /https:\/\/\S+\/verify-email#token=[A-Za-z0-9_-]+/,
  "/reset-password": /https:\/\/\S+\/reset-password#token=[A-Za-z0-9_-]+/,
} as const;

/** The newest link of this kind in the newest email to `to`, waiting for it to arrive. */
async function linkFromEmail(to: string, path: keyof typeof LINK_PATTERNS): Promise<string> {
  const mailpit = await request.newContext({ baseURL: MAILPIT });
  const pattern = LINK_PATTERNS[path];
  try {
    for (let attempt = 0; attempt < 40; attempt += 1) {
      const search = await mailpit.get(`/api/v1/search?query=${encodeURIComponent(`to:"${to}"`)}`);
      const { messages } = (await search.json()) as { messages: { ID: string }[] };
      for (const { ID } of messages ?? []) {
        const message = (await (await mailpit.get(`/api/v1/message/${ID}`)).json()) as { Text: string };
        const found = message.Text.match(pattern)?.[0];
        if (found) return found;
      }
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
  } finally {
    await mailpit.dispose();
  }
  throw new Error(`no ${path} email for ${to}`);
}

async function signIn(page: Page, email: string, password: string) {
  await page.goto("/sign-in");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Dashboard" })).toBeVisible();
}

test("sign up, confirm, sign in, sign out, reset the password", async ({ page }) => {
  test.setTimeout(90_000);
  const email = `e2e-${Date.now()}@example.com`;
  const first = "glacier-violin-tundra-41";
  const second = "zebra kettle orbit plume";

  await page.goto("/sign-up");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(first);
  await page.getByRole("radio", { name: /Researcher/ }).check();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  await expect(page.getByText(email)).toBeVisible();

  // The link carries its token after "#"; the page removes it from the address bar.
  await page.goto(await linkFromEmail(email, "/verify-email"));
  await expect(page.getByRole("heading", { name: "Email confirmed" })).toBeVisible();
  expect(new URL(page.url()).hash).toBe("");

  await signIn(page, email, first);
  await expect(page.getByRole("region", { name: "Account" }).getByText("Researcher")).toBeVisible();
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/sign-in/);

  await page.getByRole("link", { name: "Forgot password?" }).click();
  // Wait for the new page, or the sign-in page's Email field might be the one filled.
  await expect(page.getByRole("heading", { name: "Reset your password" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Send reset link" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();

  await page.goto(await linkFromEmail(email, "/reset-password"));
  await page.getByLabel("New password").fill(second);
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByRole("heading", { name: "Password changed" })).toBeVisible();

  await signIn(page, email, second);
});
