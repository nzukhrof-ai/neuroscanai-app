import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@playwright/test";

import type { ScanReport } from "../lib/api/scans";
import { analyseStudy, chooseCase, newSignedInAccount, signedInSharedAccount, STUDY_TIMEOUT } from "./support/live";
import { writeCaseFolder } from "./support/synthetic-dicom";

// From upload to PDF for real: browser, Caddy, API, worker, encryption. Creates two synthetic accounts
// and a scan in the development database, so only when asked:
//   $env:E2E_LIVE="1"; npx playwright test e2e/live-report.spec.ts
// (with the API, the worker, Caddy, Next.js and Mailpit running, and uv installed). Works with
// any report writer: it compares the page and the PDF with what the API says. What a contradicted sentence
// looks like is checked in e2e/app/report.spec.ts. The study and the report take several minutes on a CPU.

test.skip(!process.env.E2E_LIVE, "live check: set E2E_LIVE=1 to run against the real API");

const REPORT_TIMEOUT = 10 * 60_000; // the local language model on a CPU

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
  test.setTimeout(STUDY_TIMEOUT + REPORT_TIMEOUT + 120_000);
  await signedInSharedAccount(page);
  await chooseCase(page, writeCaseFolder(info.outputPath("case"), 10, 24));
  // The form is filled in from the DICOM files (D207), and the report shows what the form holds. Emptied, so
  // that the name in the files must not turn up anywhere.
  await expect(page.getByLabel("Patient name")).toHaveValue(/SYNTHETIC/);
  await page.getByLabel("Patient name").fill("");
  await page.getByLabel("Patient ID").fill("");
  const id = await analyseStudy(page);

  // It was asked for by itself after the analysis (D229).
  await page.getByRole("link", { name: "Open report" }).click();
  const article = page.getByRole("article", { name: "Report" });
  await expect(article).toBeVisible({ timeout: REPORT_TIMEOUT });
  const data = await page.evaluate(async (url) => (await (await fetch(url)).json()) as ScanReport, `/scans/${id}/report`);

  const saving = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const file = await saving;
  expect(file.suggestedFilename()).toBe(`neuroscanai-report-${id.slice(0, 8)}.pdf`);
  const pages = pdfPages(readFileSync(await file.path()));

  const checks = [...data.shown!.findings, ...data.shown!.impression];
  expect(checks.length).toBeGreaterThan(0);
  const evidence = checks.flatMap((check) => (check.reason ? [check.label, check.reason] : []));
  const notices = [data.uncertain, data.uncertain_reason, data.contradicted, data.test_fault];
  const texts = [...data.report!.findings, ...data.report!.impression, ...evidence, data.disclaimer, id];
  texts.push(...notices.filter((notice) => notice !== null));
  const pdf = pages.join(" ");
  for (const text of texts) {
    expect(pdf, "in the PDF").toContain(text);
    await expect(article, "on the page").toContainText(text);
  }
  for (const text of pages) expect(text, "the disclaimer is on every page").toContain(data.disclaimer);
  if (data.test_banner) {
    await expect(page.getByText(data.test_banner)).toBeVisible();
    for (const text of pages) expect(text, "the banner is on every page").toContain(data.test_banner);
  }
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
