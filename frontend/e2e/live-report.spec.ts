import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import type { ScanReport } from "../lib/api/scans";
import { newSignedInAccount, signedInSharedAccount } from "./support/live";
import { writeSeriesFolder } from "./support/synthetic-dicom";

// From upload to PDF for real: browser, Caddy, API, worker, encryption. Creates two synthetic accounts
// and a scan in the development database, so only when asked:
//   $env:E2E_LIVE="1"; npx playwright test e2e/live-report.spec.ts
// (with the API, the worker, Caddy, Next.js and Mailpit running, and uv installed). Start the worker with
// REPORT_WRITER=mock-report-1: the deliberate test mistake checked here comes only from the mock writer.

test.skip(!process.env.E2E_LIVE, "live check: set E2E_LIVE=1 to run against the real API");

const READ_PDF = [
  "import io, json, sys",
  "from pypdf import PdfReader",
  "pages = PdfReader(io.BytesIO(sys.stdin.buffer.read())).pages",
  "print(json.dumps([' '.join(page.extract_text().split()) for page in pages]))",
].join("\n");

/** The text of each page, read back by the backend's PDF library. */
function pdfPages(pdf: Buffer): string[] {
  const cwd = path.resolve(__dirname, "..", "..", "backend");
  return JSON.parse(execFileSync("uv", ["run", "python", "-c", READ_PDF], { cwd, input: pdf }).toString());
}

test("from upload to PDF: the PDF says what the page says", async ({ page, browser }, info) => {
  test.setTimeout(180_000);
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  // A size for which the mock model is uncertain, and the mock writer names the wrong side on purpose (D109).
  await page.getByLabel("Scan folder").setInputFiles(writeSeriesFolder(info.outputPath("cd"), 10, 24));
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible({ timeout: 60_000 });
  const id = new URL(page.url()).pathname.split("/").pop()!;

  await page.getByRole("button", { name: "Write report" }).click();
  const article = page.getByRole("article", { name: "Report" });
  await expect(article).toBeVisible({ timeout: 60_000 });
  const data = await page.evaluate(async (url) => (await (await fetch(url)).json()) as ScanReport, `/scans/${id}/report`);
  expect(data.test_fault, "no deliberate mistake any more: choose another size").not.toBeNull();
  expect(data.uncertain, "not uncertain any more: choose another size").not.toBeNull();

  const saving = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const file = await saving;
  expect(file.suggestedFilename()).toBe(`neuroscanai-report-${id.slice(0, 8)}.pdf`);
  const pages = pdfPages(readFileSync(await file.path()));

  const checks = [...data.checks!.findings, ...data.checks!.impression];
  expect(checks.map((check) => check.status)).toContain("contradicted");
  const evidence = checks.filter((check) => check.status !== "no_location_claim").map((check) => check.evidence);
  const texts = [...data.report!.findings, ...data.report!.impression, ...evidence];
  texts.push(data.uncertain!, data.contradicted!, data.test_fault!, data.disclaimer, "Location contradicted", id);
  const pdf = pages.join(" ");
  for (const text of texts) {
    expect(pdf, "in the PDF").toContain(text);
    await expect(article, "on the page").toContainText(text);
  }
  for (const text of pages) expect(text, "the disclaimer is on every page").toContain(data.disclaimer);
  expect(pdf, "the fake patient name of the upload").not.toMatch(/SYNTHETIC/i);

  // Another account gets neither the report nor the PDF.
  const context = await browser.newContext();
  const stranger = await context.newPage();
  await newSignedInAccount(stranger);
  await stranger.goto(`/analyses/${id}/report`);
  await expect(stranger.getByRole("heading", { level: 1, name: "Scan not found" })).toBeVisible();
  const statuses = await stranger.evaluate(
    async (scan) => Promise.all(["", "/pdf"].map(async (end) => (await fetch(`/scans/${scan}/report${end}`)).status)),
    id,
  );
  expect(statuses).toEqual([404, 404]);
  await context.close();
});
