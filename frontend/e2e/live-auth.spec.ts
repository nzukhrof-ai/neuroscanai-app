import { createHmac } from "node:crypto";

import { expect, request, test, type Page } from "@playwright/test";

// The whole account flow against the real API and Mailpit, in a real browser:
// sign up, confirm from the email, sign in, sign out, forgot password, reset from the email,
// sign in with the new password, turn on two-factor (a real code computed from the key the page
// shows), sign in through the code step with a recovery code, turn it off. Creates a synthetic account (e2e-<time>@example.com) in the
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

  // Two-factor against the real API: the key the page shows, a real TOTP code from it.
  await page.goto("/settings/security");
  await page.getByRole("button", { name: "Turn on" }).click();
  await page.getByLabel("Current password").fill(second);
  await page.getByRole("button", { name: "Continue" }).click();
  await expect(page.getByRole("img", { name: "QR code for your authenticator app" })).toBeVisible();
  const key = (await page.getByLabel("Setup key").textContent())!.replace(/\s+/g, "");
  await page.getByLabel("6-digit code").fill(totp(key));
  await page.getByRole("button", { name: "Turn on" }).click();
  const list = page.getByRole("list", { name: "Recovery codes" });
  await expect(list.getByRole("listitem")).toHaveCount(10);
  const codes = await list.getByRole("listitem").allTextContents();
  await page.getByRole("checkbox", { name: "I have saved these codes somewhere safe" }).check();
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByText("Authenticator app: On")).toBeVisible();

  // Sign out, then in again through the code step, with a recovery code (the app's code of this
  // 30 seconds was just used, and the API accepts each step only once).
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/sign-in/);
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(second);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page).toHaveURL(/\/sign-in\/code/);
  await page.getByLabel("Code").fill(codes[0]!);
  await page.getByRole("button", { name: "Verify" }).click();
  // Signed out from the security page, so sign-in brings the browser back there (`next`).
  await expect(page.getByRole("heading", { level: 1, name: "Security" })).toBeVisible();

  // Turn it off again, with another recovery code.
  await page.getByRole("button", { name: "Turn off" }).click();
  const dialog = page.getByRole("dialog", { name: "Turn off two-factor authentication?" });
  await dialog.getByLabel("Current password").fill(second);
  await dialog.getByLabel("Code").fill(codes[1]!);
  await dialog.getByRole("button", { name: "Turn off" }).click();
  await expect(page.getByText("Authenticator app: Off")).toBeVisible();
});

/** The current RFC 6238 code for a base32 key (SHA-1, 6 digits, 30 seconds), as an app shows it. */
function totp(base32: string): string {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of base32.toUpperCase().replace(/=+$/, "")) {
    bits += alphabet.indexOf(char).toString(2).padStart(5, "0");
  }
  const key = Buffer.from((bits.match(/.{8}/g) ?? []).map((byte) => parseInt(byte, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30_000)));
  const mac = createHmac("sha1", key).update(counter).digest();
  const offset = mac[mac.length - 1]! & 0x0f;
  const value = (mac.readUInt32BE(offset) & 0x7fffffff) % 1_000_000;
  return String(value).padStart(6, "0");
}
