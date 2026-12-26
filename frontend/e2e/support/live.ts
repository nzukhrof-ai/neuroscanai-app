import { expect, request, type Page } from "@playwright/test";

import { PASSWORD } from "./fake-api";

// Shared by the live checks (E2E_LIVE=1): reading emails from Mailpit, signing in, and making a
// synthetic account (e2e-<time>@example.com) in the development database.

const MAILPIT = process.env.MAILPIT_URL ?? "http://127.0.0.1:8025";

// One fixed pattern per kind of email link (no pattern is built from a variable).
const LINK_PATTERNS = {
  "/verify-email": /https:\/\/\S+\/verify-email#token=[A-Za-z0-9_-]+/,
  "/reset-password": /https:\/\/\S+\/reset-password#token=[A-Za-z0-9_-]+/,
} as const;

/** The newest link of this kind in the newest email to `to`, waiting for it to arrive. */
export async function linkFromEmail(to: string, path: keyof typeof LINK_PATTERNS): Promise<string> {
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

/**
 * Opens a page and waits until its script runs (it then asks who is signed in). Text typed before
 * that is lost, which happens on a development server that is still compiling the page.
 */
async function openReady(page: Page, path: string) {
  const asked = page.waitForResponse((response) => new URL(response.url()).pathname === "/auth/me");
  await page.goto(path);
  await asked;
}

export async function signIn(page: Page, email: string, password: string) {
  await openReady(page, "/sign-in");
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
}

/** Signs up, confirms from the email and signs in. Returns the address. */
export async function newSignedInAccount(page: Page, role: "Clinician" | "Researcher" = "Researcher"): Promise<string> {
  const email = `e2e-${Date.now()}@example.com`;
  await openReady(page, "/sign-up");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("radio", { name: role }).check();
  await page.getByRole("checkbox").check();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  await page.goto(await linkFromEmail(email, "/verify-email"));
  await expect(page.getByRole("heading", { name: "Email confirmed" })).toBeVisible();
  await signIn(page, email, PASSWORD);
  return email;
}

let shared: string | null = null;

/**
 * Signs in with one account for all tests of a run. The API allows 10 new accounts an hour from one
 * address, so an account per test would soon stop the live checks.
 */
export async function signedInSharedAccount(page: Page): Promise<void> {
  if (shared) await signIn(page, shared, PASSWORD);
  else shared = await newSignedInAccount(page);
}

/** The real 3D models need several minutes for a study on a CPU, and load with the first one. */
export const STUDY_TIMEOUT = 20 * 60_000;

/** Opens the upload page in its 3D mode and fills both boxes from one case folder. */
export async function chooseCase(page: Page, folder: string) {
  await page.goto("/analyses/new");
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("Case folder").setInputFiles(folder);
  await expect(page.getByRole("button", { name: "Analyse scan" })).toBeEnabled();
}

/** Waits until the analysis has ended. The report that follows by itself (D229) is not waited for. */
export async function viewResult(page: Page, timeout: number) {
  const early = page.getByRole("button", { name: "View result now" });
  const ended = page.getByRole("heading", { level: 1, name: /^(Analysis result|Scan not accepted)$/ });
  await expect(early.or(ended)).toBeVisible({ timeout });
  if (await early.isVisible()) await early.click();
  await expect(ended).toBeVisible();
}

/** Sends the chosen study and waits for its result. Returns the scan's id. */
export async function analyseStudy(page: Page): Promise<string> {
  await page.getByRole("button", { name: "Analyse scan" }).click();
  await viewResult(page, STUDY_TIMEOUT);
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible();
  return new URL(page.url()).pathname.split("/").pop()!;
}
