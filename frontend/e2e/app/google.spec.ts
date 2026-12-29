import { APP_CODE, PASSWORD } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The pages Google's callback sends the browser to (docs/api.md), against the fake API (D91).
// "Sign in with Google" is a real link; the fake answers /auth/google/start with the redirect
// the callback would send after the trip to Google.

test.describe("after Google", () => {
  test.beforeEach(({ allow401 }) => allow401()); // signed out at first

  test("link to an existing account with its password, then the dashboard", async ({ page, api }) => {
    api.googlePending = { kind: "link", email: api.user.email };
    // Every page load asks who is signed in; signed out, that check itself tries one refresh, in the
    // background. Wait for it on both pages, so it is not mistaken for an answer to the password.
    const sessionChecked = () =>
      page.waitForResponse((response) => new URL(response.url()).pathname === "/auth/refresh");
    let checked = sessionChecked();
    await page.goto("/sign-in");
    await checked;
    checked = sessionChecked();
    await page.getByRole("link", { name: "Sign in with Google" }).click();
    await checked;

    await expect(page).toHaveURL(/\/sign-in\/google\/link$/);
    await expect(page.getByRole("heading", { name: "Link your Google account" })).toBeVisible();
    await expect(page.getByText(api.user.email).first()).toBeVisible();

    // A wrong password is the answer, not an expired session: no refresh, nothing sent again.
    const refreshesBefore = api.count("POST /auth/refresh");
    const callsBefore = api.calls.length;
    await page.getByLabel("Password", { exact: true }).fill("not the password at all");
    await page.getByRole("button", { name: "Link and sign in" }).click();
    await expect(page.getByText("Password is incorrect.")).toBeVisible();
    expect(api.count("POST /auth/refresh")).toBe(refreshesBefore);
    expect(api.calls.slice(callsBefore)).toEqual(["POST /auth/google/link"]); // and nothing else

    await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await page.getByRole("button", { name: "Link and sign in" }).click();
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
    expect(api.count("POST /auth/google/link")).toBe(2);
  });

  test("link to an account with two-factor on: the code step follows", async ({ page, api }) => {
    api.user.two_factor_enabled = true;
    api.googlePending = { kind: "link", email: api.user.email };
    await page.goto("/sign-in/google/link");
    await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
    await page.getByRole("button", { name: "Link and sign in" }).click();

    await expect(page).toHaveURL(/\/sign-in\/code$/);
    await page.getByLabel("Code").fill(APP_CODE);
    await page.getByRole("button", { name: "Verify" }).click();
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
  });

  test("finish sign-up: consent and role, then the dashboard", async ({ page, api }) => {
    api.googleLandsOn = "/sign-up/google";
    api.googlePending = { kind: "sign_up", email: "new.researcher@example.com" };
    await page.goto("/sign-in");
    await page.getByRole("link", { name: "Sign in with Google" }).click();

    await expect(page.getByRole("heading", { name: "Finish creating your account" })).toBeVisible();
    await expect(page.getByText("new.researcher@example.com")).toBeVisible();
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByText("Agree to the privacy notice to create an account.")).toBeVisible();

    await page.getByRole("radio", { name: /Researcher/ }).check();
    await page.getByRole("checkbox").check();
    await page.getByRole("button", { name: "Create account" }).click();

    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
    const account = page.getByRole("region", { name: "Account" });
    await expect(account.getByText("Researcher", { exact: true })).toBeVisible();
    await page.goto("/settings"); // there is no password yet (D243)
    await expect(page.getByRole("button", { name: "Set a password" })).toBeVisible();
  });

  test("an expired step offers to start again", async ({ page, api }) => {
    api.googlePending = null;
    await page.goto("/sign-in/google/link");
    await expect(page.getByText("This step has expired. Start again with Sign in with Google.")).toBeVisible();
    await expect(page.getByRole("link", { name: "Sign in with Google" })).toBeVisible();
    await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  });

  test("the wrong page for the step goes to the right one", async ({ page, api }) => {
    api.googlePending = { kind: "sign_up", email: "new.researcher@example.com" };
    await page.goto("/sign-in/google/link");
    await expect(page).toHaveURL(/\/sign-up\/google$/);
    await expect(page.getByRole("heading", { name: "Finish creating your account" })).toBeVisible();
  });
});
