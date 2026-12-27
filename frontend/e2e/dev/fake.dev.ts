import { test } from "@playwright/test";

import { APP_CODE, PASSWORD } from "../support/fake-api";
import { ADMIN, CLINICIAN, EXPIRED_TOKEN, FakeApp, GOOGLE_ONLY, LOCKED, RESEARCHER, UNCONFIRMED } from "../support/fake-app";

// "npm run dev:fake": not a test. Opens the app on made-up data and stays until the window is closed.
// The name does not end in .spec.ts on purpose: no other Playwright configuration may pick it up.

test("the app on made-up data", async ({ context, baseURL }) => {
  await new FakeApp().install(context);
  const closed = new Promise<void>((resolve) => {
    context.on("close", () => resolve());
    context.on("page", (page) =>
      page.on("close", () => {
        if (context.pages().length === 0) resolve();
      }),
    );
  });
  const page = await context.newPage();
  await page.goto("/");
  console.log(
    [
      "",
      `  The app runs on made-up data at ${baseURL}, only in the window that just opened.`,
      `  Signed in as ${CLINICIAN}. Also: ${RESEARCHER}, ${ADMIN}, ${GOOGLE_ONLY} (no password of its own)`,
      `  Password for all: ${PASSWORD}   Authenticator code: ${APP_CODE}`,
      `  Sign out first: ${UNCONFIRMED} is not confirmed yet, ${LOCKED} is slow, then locked.`,
      `  Email links: /verify-email#token=${"any-link".padEnd(43, "x")}, /reset-password#token=(the same); expired: ${EXPIRED_TOKEN}`,
      "  Close the window to stop.",
      "",
    ].join("\n"),
  );
  await closed;
});
