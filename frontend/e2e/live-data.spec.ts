import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import { PASSWORD } from "./support/fake-api";
import { newSignedInAccount } from "./support/live";
import { writeSeriesFolder } from "./support/synthetic-dicom";

// M7 for real (browser, Caddy, API, worker, encryption): upload, the Benchmarks page, export my data,
// delete my account. Creates a synthetic account in the development database and deletes it again:
//   $env:E2E_LIVE="1"; npx playwright test e2e/live-data.spec.ts
// (with the API, the worker, Caddy, Next.js and Mailpit running, and uv installed).

test.skip(!process.env.E2E_LIVE, "live check: set E2E_LIVE=1 to run against the real API");

const BACKEND = path.resolve(__dirname, "..", "..", "backend");

const READ_ZIP = [
  "import io, json, sys, zipfile",
  "z = zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read()))",
  "assert z.testzip() is None",
  "print(json.dumps({'names': z.namelist(), 'log': json.loads(z.read('security-log.json'))}))",
].join("\n");

// Rows that still point to the scan or the account after the deletion (0 expected for each).
const LEFT_OVER = [
  "import sys",
  "from sqlalchemy import text",
  "from app.db.session import get_engine",
  "scan, email = sys.argv[1], sys.argv[2]",
  "with get_engine().connect() as db:",
  "    print(db.execute(text('SELECT (SELECT count(*) FROM scans WHERE id = :s) + (SELECT count(*) FROM users WHERE email = :e)'), {'s': scan, 'e': email}).scalar_one())",
].join("\n");

function python(code: string, args: string[] = [], input?: Buffer): string {
  return execFileSync("uv", ["run", "python", "-c", code, ...args], { cwd: BACKEND, input }).toString();
}

interface LogEntry {
  event: string;
  details: Record<string, unknown>;
}

test("upload, benchmarks, export my data and delete my account, behind Caddy", async ({ page, browser }, info) => {
  test.setTimeout(240_000);
  const email = await newSignedInAccount(page);

  // A failed sign-in from another browser: in the export without its address (D127).
  const context = await browser.newContext();
  const stranger = await context.newPage();
  await stranger.goto("/sign-in");
  await stranger.getByLabel("Email").fill(email);
  await stranger.getByLabel("Password", { exact: true }).fill("not the password at all");
  await stranger.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(stranger.getByText("Email or password is incorrect.")).toBeVisible();
  await context.close();

  await page.goto("/analyses/new");
  await page.getByLabel("Scan folder").setInputFiles(writeSeriesFolder(info.outputPath("cd"), 12, 24));
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible({ timeout: 60_000 });
  const id = new URL(page.url()).pathname.split("/").pop()!;

  await page.getByRole("link", { name: "Benchmarks" }).click();
  await expect(page.getByRole("table", { name: "Models chosen for the app" })).toBeVisible();
  await expect(page.getByText("Offline evaluation on Kaggle, not the model running in this app").first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Limitations" })).toBeVisible();

  await page.goto("/settings/data");
  await page.getByRole("button", { name: "Download my data" }).click();
  const dialog = page.getByRole("dialog", { name: "Download your data" });
  await dialog.getByLabel("Current password").fill(PASSWORD);
  const saving = page.waitForEvent("download");
  await dialog.getByRole("button", { name: "Download", exact: true }).click();
  const zip = JSON.parse(python(READ_ZIP, [], readFileSync(await (await saving).path()))) as {
    names: string[];
    log: LogEntry[];
  };
  const folder = zip.names.find((name) => name.endsWith(`_${id}/result.json`));
  expect(folder, "the scan's folder").toBeDefined();
  expect(zip.names).toEqual(expect.arrayContaining(["README.txt", "account.json", "security-log.json"]));
  expect(zip.names).toContain(folder!.replace("result.json", "image.nii.gz"));
  const failed = zip.log.filter((entry) => entry.event === "auth.login_failed");
  expect(failed.length).toBeGreaterThanOrEqual(1);
  for (const entry of failed) expect(entry.details).not.toHaveProperty("ip");
  const signIns = zip.log.filter((entry) => entry.event === "auth.login_succeeded");
  expect(signIns.length).toBeGreaterThanOrEqual(1);
  for (const entry of signIns) expect(entry.details).toHaveProperty("ip");

  await page.getByRole("button", { name: "Delete my account" }).click();
  const deleting = page.getByRole("dialog", { name: "Delete your account?" });
  await deleting.getByLabel("Current password").fill(PASSWORD);
  await deleting.getByRole("checkbox").check();
  await deleting.getByRole("button", { name: "Delete my account" }).click();
  await expect(page).toHaveURL(/\/sign-in\?reason=account_deleted$/);

  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText("Email or password is incorrect.")).toBeVisible();
  expect(python(LEFT_OVER, [id, email]).trim(), "rows left for the scan and the account").toBe("0");
});
