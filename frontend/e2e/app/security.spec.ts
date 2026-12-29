import { readFile } from "node:fs/promises";

import { APP_CODE, PASSWORD, SECRET } from "../support/fake-api";
import { expect, test } from "./fixtures";

// Settings / Security in a real browser, against the fake API (D91).

test.describe("security settings", () => {
  test("turn on two-factor: QR code drawn in the page, a code, recovery codes copied and downloaded", async ({
    page,
    api,
    context,
    allow401,
  }) => {
    allow401(); // one wrong code on purpose
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    api.signIn();
    const origin = new URL(test.info().project.use.baseURL!).origin;
    const elsewhere: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).origin !== origin) elsewhere.push(request.url());
    });

    await page.goto("/settings");
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "Two-factor authentication" })).toBeVisible();

    await page.getByRole("button", { name: "Turn on" }).click();
    await page.getByLabel("Current password").fill(PASSWORD);
    await page.getByRole("button", { name: "Continue" }).click();

    const qr = page.getByRole("img", { name: "QR code for your authenticator app" });
    await expect(qr).toBeVisible();
    expect((await qr.locator("path").getAttribute("d"))?.length).toBeGreaterThan(100);
    await expect(page.getByLabel("Setup key")).toHaveText(SECRET.replace(/(.{4})(?=.)/g, "$1 "));

    await page.getByLabel("6-digit code").fill("000000");
    await page.getByRole("button", { name: "Turn on" }).click();
    await expect(page.getByText(/The code is incorrect/)).toBeVisible();

    await page.getByLabel("6-digit code").fill(APP_CODE);
    await page.getByRole("button", { name: "Turn on" }).click();
    const list = page.getByRole("list", { name: "Recovery codes" });
    await expect(list.getByRole("listitem")).toHaveCount(10);
    const codes = await list.getByRole("listitem").allTextContents();

    await page.getByRole("button", { name: "Copy codes" }).click();
    await expect(page.getByText("Copied.")).toBeVisible();
    // Windows' clipboard hands back CRLF line ends; the page wrote one code per "\n" line.
    const pasted = await page.evaluate(() => navigator.clipboard.readText());
    expect(pasted.replace(/\r\n/g, "\n")).toBe(codes.join("\n"));

    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByRole("button", { name: "Download as text file" }).click(),
    ]);
    expect(download.suggestedFilename()).toBe("neuroscanai-recovery-codes.txt");
    const text = await readFile((await download.path())!, "utf8");
    expect(text).toContain("Account: clinician@example.com");
    for (const code of codes) expect(text).toContain(code);

    const done = page.getByRole("button", { name: "Done" });
    await expect(done).toBeDisabled();
    await page.getByRole("checkbox", { name: "I have saved these codes somewhere safe" }).check();
    await done.click();
    await expect(list).toBeHidden();
    await expect(page.getByText("Authenticator app: On")).toBeVisible();

    // The secret never left the site: no request went anywhere else.
    expect(elsewhere).toEqual([]);
    // Every POST carried the CSRF header (the fake refuses one without it).
    expect(api.calls.filter((call) => call.startsWith("POST") && call !== "POST /auth/activity")).toEqual([
      "POST /auth/2fa/setup",
      "POST /auth/2fa/confirm",
      "POST /auth/2fa/confirm",
    ]);
  });

  test("a wrong password is answered once: no refresh, not sent again, still signed in", async ({
    page,
    api,
    allow401,
  }) => {
    allow401();
    api.signIn();
    await page.goto("/settings/security");
    await page.getByRole("button", { name: "Turn on" }).click();
    await page.getByLabel("Current password").fill("not the password at all");
    await page.getByRole("button", { name: "Continue" }).click();

    await expect(page.getByText("Password is incorrect.")).toBeVisible();
    expect(api.count("POST /auth/2fa/setup")).toBe(1);
    expect(api.count("POST /auth/refresh")).toBe(0);
    await expect(page).toHaveURL(/\/settings\/security$/);
    expect(api.signedIn).toBe(true);
  });

  test("an expired access token is refreshed once, then the setup goes through", async ({
    page,
    api,
    allow401,
  }) => {
    allow401();
    api.signIn();
    await page.goto("/settings/security");
    await expect(page.getByRole("heading", { level: 2, name: "Two-factor authentication" })).toBeVisible();
    await expect.poll(() => api.count("POST /auth/activity")).toBe(1); // sent on opening the page (D251)
    api.expireAccessToken();

    await page.getByRole("button", { name: "Turn on" }).click();
    await page.getByLabel("Current password").fill(PASSWORD);
    await page.getByRole("button", { name: "Continue" }).click();

    await expect(page.getByRole("img", { name: "QR code for your authenticator app" })).toBeVisible();
    expect(api.count("POST /auth/refresh")).toBe(1);
    expect(api.count("POST /auth/2fa/setup")).toBe(2); // the 401, then the retry
  });

  test("new recovery codes, then turn off with a recovery code", async ({ page, api }) => {
    api.signIn({ two_factor_enabled: true });
    await page.goto("/settings/security");
    await expect(page.getByText("Authenticator app: On")).toBeVisible();

    await page.getByRole("button", { name: "New recovery codes" }).click();
    let dialog = page.getByRole("dialog", { name: "Make new recovery codes?" });
    await dialog.getByLabel("Current password").fill(PASSWORD);
    await dialog.getByLabel("Code").fill(APP_CODE);
    await dialog.getByRole("button", { name: "Make new codes" }).click();
    const list = page.getByRole("list", { name: "Recovery codes" });
    await expect(list.getByRole("listitem")).toHaveCount(10);
    const recoveryCode = (await list.getByRole("listitem").first().textContent())!;
    await page.getByRole("checkbox", { name: "I have saved these codes somewhere safe" }).check();
    await page.getByRole("button", { name: "Done" }).click();

    await page.getByRole("button", { name: "Turn off" }).click();
    dialog = page.getByRole("dialog", { name: "Turn off two-factor authentication?" });
    await dialog.getByLabel("Current password").fill(PASSWORD);
    await dialog.getByLabel("Code").fill(recoveryCode.toLowerCase());
    await dialog.getByRole("button", { name: "Turn off" }).click();

    await expect(
      page.getByText("Two-factor authentication is off. Your other sessions were signed out."),
    ).toBeVisible();
    await expect(page.getByText("Authenticator app: Off")).toBeVisible();
  });

  test("sign out of all devices asks first, then ends the session", async ({ page, api, allow401 }) => {
    allow401(); // signed out afterwards
    api.signIn();
    await page.goto("/settings/security");
    await page.getByRole("button", { name: "Sign out of all devices" }).click();
    const dialog = page.getByRole("dialog", { name: "Sign out of all devices?" });
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
    expect(api.count("POST /auth/logout-all")).toBe(0);

    await page.getByRole("button", { name: "Sign out of all devices" }).click();
    await dialog.getByRole("button", { name: "Sign out everywhere" }).click();
    await expect(page).toHaveURL(/\/sign-in/);
    expect(api.count("POST /auth/logout-all")).toBe(1);
  });
});
