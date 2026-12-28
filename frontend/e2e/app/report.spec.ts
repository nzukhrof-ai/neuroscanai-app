import { readFileSync } from "node:fs";

import type { Locator, Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { olderReport, NOTE_2D, report2d, reportOf, TEST_DETAILS } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The report page. These tests run three times: Chromium, Firefox, and a phone with a touch screen
// (playwright.ci.config.ts). Nothing here hovers: on a phone there is no hover.

const PAGE = `/analyses/${SCAN_ID}/report`;
const PDF_CALL = `GET /scans/${SCAN_ID}/report/pdf`;
const SIZE = 64;

const article = (page: Page) => page.getByRole("article", { name: "Report" });
const row = (page: Page, sentence: string) => article(page).getByRole("listitem").filter({ hasText: sentence });

test.beforeEach(({ api }) => {
  api.signIn();
  api.scanImage = greyPng(headPixels(SIZE), SIZE, SIZE);
  api.scanMask = pngMask(tumorPixels(SIZE), SIZE, SIZE);
});

/** The page asks every 1.5 seconds and needs three answers: too close to the usual 5 seconds. */
const WRITTEN = { timeout: 15_000 };

test.describe("in Karachi", () => {
  test.use({ timezoneId: "Asia/Karachi" });
  test("the browser's time zone goes with the request, for the dates in the report", async ({ page, api }) => {
    api.report = reportOf();
    await page.goto(PAGE);
    await expect(article(page)).toBeVisible();
    await expect(page.getByText("Written 15 Dec 2026, 15:01")).toBeVisible();
    expect(api.queries[api.calls.indexOf(`GET /scans/${SCAN_ID}/report`)]).toBe("?tz=Asia%2FKarachi");
  });
});

test.describe("reading and downloading", () => {
  let press: (target: Locator) => Promise<void>;
  test.beforeEach(({ hasTouch }) => {
    press = (target) => (hasTouch ? target.tap() : target.click());
  });

  test("from the result: write the report, wait, read it, and open it again later", async ({ page, api }) => {
    await page.goto(`/analyses/${SCAN_ID}`);
    await press(page.getByRole("button", { name: "Write report" }));
    await expect(page).toHaveURL(new URL(PAGE, page.url()).href);
    await expect(page.getByRole("heading", { level: 1, name: "Report in progress" })).toBeVisible();
    await expect(article(page)).toBeVisible(WRITTEN);
    expect(api.count(`POST /scans/${SCAN_ID}/report`)).toBe(1);

    await press(page.getByRole("link", { name: "Back to the result" }));
    await press(page.getByRole("link", { name: "Open report" }));
    await expect(article(page)).toBeVisible();
    expect(api.count(`POST /scans/${SCAN_ID}/report`)).toBe(1);
  });

  test("every sentence shows its label, and the doubtful ones why, without hovering", async ({ page, api }) => {
    const data = reportOf();
    api.report = data;
    await page.goto(PAGE);
    const plain = await row(page, data.document!.findings[1]!.text).evaluate((e) => getComputedStyle(e).backgroundColor);
    for (const part of ["findings", "impression"] as const) {
      for (const { text: sentence, check } of data.document![part]) {
        if (!check) continue; // the app's own last line
        const { status, label, reason } = check;
        const item = row(page, sentence);
        const words = status === "no_location_claim" ? "No location claim" : label;
        await expect(item.getByText(words, { exact: true })).toHaveCount(1);
        await expect(item.locator("svg")).toHaveCount(status === "verified" ? 1 : 0);
        const doubtful = status === "contradicted" || status === "cannot_verify";
        expect(reason !== null).toBe(doubtful);
        if (reason) await expect(item.getByText(reason)).toBeVisible();
        const background = await item.evaluate((e) => getComputedStyle(e).backgroundColor);
        expect(background !== plain, `${sentence} is highlighted`).toBe(doubtful);
      }
    }
    for (const notice of [data.uncertain, data.contradicted, data.test_fault, data.test_model, data.disclaimer]) {
      await expect(article(page).getByText(notice!)).toBeVisible();
    }
    await expect(page.getByTestId("test-banner")).toHaveCount(0);
    await expect(page.getByText(/cgvm|mock-/)).toHaveCount(0); // no model names (owner's rule)
  });

  test("an older report keeps the banner and says which checker it had", async ({ page, api }) => {
    api.report = olderReport();
    await page.goto(PAGE);
    await expect(article(page).getByText("Checked by the earlier test checker.")).toBeVisible();
    await expect(page.getByTestId("test-banner")).toHaveText("Test version \u2014 report checking is simulated");
  });

  test("a 2D image: one note why no location is named, and no column of statuses", async ({ page, api }) => {
    api.report = report2d();
    await page.goto(PAGE);
    await expect(article(page).getByText(NOTE_2D)).toBeVisible();
    await expect(article(page).getByText("The appearance suggests a glioma (model confidence 93%).")).toBeVisible();
    await expect(article(page).getByText("No location claim", { exact: true })).toHaveCount(0); // D236
    await expect(article(page).getByText("\u2013", { exact: true })).toHaveCount(0);
    await expect(article(page).locator("li svg")).toHaveCount(0);
  });

  test("the PDF is saved unchanged, also when the session has to be refreshed first", async ({
    page,
    api,
    allow401,
  }) => {
    allow401();
    api.report = reportOf();
    await page.goto(PAGE);
    await expect(article(page)).toBeVisible();
    api.expireAccessToken();
    const saving = page.waitForEvent("download");
    await press(page.getByRole("button", { name: "Download PDF" }));
    const file = await saving;
    expect(file.suggestedFilename()).toBe("neuroscanai-report-00000000.pdf");
    expect(readFileSync(await file.path()).equals(api.reportPdf)).toBe(true);
    expect(api.count("POST /auth/refresh")).toBe(1);
  });

  test("a failed report says why and is asked for again", async ({ page, api }) => {
    const error = "The report could not be written. Try again.";
    api.report = reportOf({ status: "failed", error, report: null, checks: null });
    await page.goto(PAGE);
    await expect(page.getByText(error)).toBeVisible();
    await press(page.getByRole("button", { name: "Try again" }));
    await expect(article(page)).toBeVisible(WRITTEN);
    expect(api.count(`POST /scans/${SCAN_ID}/report`)).toBe(1);
  });
});

test("the report fits the window, and the PDF button can be reached with the keyboard", async ({ page, api }) => {
  api.report = reportOf();
  await page.goto(PAGE);
  await expect(article(page)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);

  const button = page.getByRole("button", { name: "Download PDF" });
  for (let i = 0; i < 30 && !(await button.evaluate((e) => e === document.activeElement)); i += 1) {
    await page.keyboard.press("Tab");
  }
  const saving = page.waitForEvent("download");
  await page.keyboard.press("Enter");
  await saving;
  expect(api.count(PDF_CALL)).toBe(1);
});

test("the patient details are in the header and can be changed there (D207)", async ({ page, api }) => {
  api.report = reportOf();
  api.patient = TEST_DETAILS;
  await page.goto(PAGE);
  await expect(article(page)).toContainText("Test Patient 001");
  await expect(article(page)).toContainText("Made-up headache for three weeks.");
  await page.getByRole("button", { name: "Edit patient details" }).click();
  const dialog = page.getByRole("dialog", { name: "Edit patient details" });
  await expect(dialog.getByLabel("Patient name")).toHaveValue("Test Patient 001");
  await dialog.getByLabel("Patient name").fill("Test Patient 002");
  await dialog.getByLabel("Referring doctor").fill("");
  await dialog.getByRole("button", { name: "Save" }).click();
  await expect(dialog).toBeHidden();
  await expect(article(page)).toContainText("Test Patient 002");
  expect(api.patient).toEqual({ ...TEST_DETAILS, name: "Test Patient 002", referring_doctor: null });
  expect(api.count(`POST /scans/${SCAN_ID}/report`)).toBe(0); // the report is not written again
});

test("a coloured first sentence has the space of the other sections above it (D235)", async ({ page, api }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  const box = async (name: string) => (await page.getByRole("region", { name, exact: true }).boundingBox())!;
  const space = async (above: string, name: string) => {
    const upper = await box(above);
    const first = page.getByRole("region", { name, exact: true }).getByRole("listitem").first();
    return Math.round((await first.boundingBox())!.y - upper.y - upper.height);
  };
  api.report = reportOf();
  for (const sentences of [api.report.document!.findings, api.report.document!.impression]) {
    sentences[0]!.check = { ...sentences[0]!.check!, status: "contradicted" };
  }
  await page.goto(PAGE);
  await expect(page.getByRole("article", { name: "Report" })).toBeVisible();
  const [examination, technique] = [await box("Examination"), await box("Technique")];
  const usual = Math.round(technique.y - examination.y - examination.height);
  expect(usual).toBeGreaterThan(10);
  expect(await space("Clinical indication", "Findings")).toBe(usual);
  expect(await space("Findings", "Impression")).toBe(usual);
});
