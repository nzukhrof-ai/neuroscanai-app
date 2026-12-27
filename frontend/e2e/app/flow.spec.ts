import type { Page } from "@playwright/test";

import { madeUpHistory, SCAN_ID } from "../support/fake-api";
import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { reportOf, TEST_DETAILS } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The way through the app (D228, D229): one clear button on each page, nothing sent before it is
// pressed, and the report that follows an analysis by itself.

const RESULT = `/analyses/${SCAN_ID}`;
const WRITE = `POST /scans/${SCAN_ID}/report`;
const image = greyPng(headPixels(128), 128, 128);
const scan = { name: "scan.png", mimeType: "image/png", buffer: image };

test.beforeEach(({ api }) => {
  api.signIn();
  api.scanImage = image;
  api.scanMask = pngMask(tumorPixels(128), 128, 128);
  api.history = madeUpHistory(8);
});

/** The filled buttons one can see, by their words. */
const primary = async (page: Page) =>
  (await page.locator(".bg-accent.text-on-accent:is(a, button):visible").allTextContents()).map((text) => text.trim());

test("one primary button on each page", async ({ page, api }) => {
  const expectPrimary = async (address: string, heading: RegExp | string, names: string[]) => {
    await page.goto(address);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect.poll(() => primary(page), address).toEqual(names);
  };
  await expectPrimary("/", /^Good /, ["New analysis"]);
  await expectPrimary("/analyses/new", "New analysis", ["Analyse scan"]);
  await expectPrimary("/history", "History", ["New analysis"]);
  await expectPrimary(RESULT, "Analysis result", ["Write report"]);
  api.report = reportOf();
  await expectPrimary(RESULT, "Analysis result", ["Open report"]);
  await expectPrimary(`${RESULT}/report`, "Brain MRI analysis report", ["Approve report"]);
  api.report.review!.approved = true;
  api.patient = TEST_DETAILS;
  await expectPrimary(`${RESULT}/report`, "Brain MRI analysis report", ["Download PDF"]);
  api.history = [];
  await expectPrimary("/", /^Good /, ["New analysis"]);
  await expectPrimary("/history", "History", ["New analysis"]);
  Object.assign(api.scan, { status: "rejected", error: "Not a brain MRI.", facts: null });
  await expectPrimary(RESULT, "Scan not accepted", ["New analysis"]);
});

test("the dashboard's table stays inside its card, and needs no scrolling on a desktop", async ({ page }) => {
  for (const width of [390, 768, 1024, 1200, 1264, 1280, 1440, 1920]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/");
    const table = page.getByRole("table", { name: "Recent analyses" });
    await expect(table).toBeVisible();
    const card = (await page.getByRole("region", { name: "Recent analyses" }).boundingBox())!;
    const box = await table.locator("..").evaluate((element) => {
      const { right } = element.getBoundingClientRect();
      return { right, scrolls: element.scrollWidth > element.clientWidth, clips: getComputedStyle(element).overflowX === "auto" };
    });
    expect(box.right, String(width)).toBeLessThanOrEqual(card.x + card.width);
    expect(box.clips, String(width)).toBe(true);
    const [header, first] = await Promise.all([0, 1].map((row) => table.getByRole("row").nth(row).locator("th, td").first().boundingBox()));
    expect(header!.y + header!.height, `header above the rows at ${width}`).toBeLessThanOrEqual(first!.y + 1);
    if (width >= 1200) expect(box.scrolls, String(width)).toBe(false);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
  }
});

for (const [width, height] of [[1440, 900], [390, 700]] as const) {
  test(`Analyse scan and the chosen file are in view without scrolling, and nothing is sent before (${width} px)`, async ({ page, api }) => {
    await page.setViewportSize({ width, height });
    await page.goto("/analyses/new");
    const button = page.getByRole("button", { name: "Analyse scan" });
    await expect(button).toBeInViewport({ ratio: 1 });
    await expect(button).toBeDisabled();
    await page.getByLabel("Scan file").setInputFiles(scan);
    await expect(page.getByTestId("chosen")).toContainText("scan.png");
    await expect(page.getByTestId("chosen")).toBeInViewport({ ratio: 1 });
    await expect(page.getByRole("button", { name: "Change file" })).toBeVisible();
    await page.getByLabel("Patient name").fill("Test Patient 001");
    await expect(button).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    expect(api.calls.filter((call) => !call.startsWith("GET ") && !call.startsWith("POST /auth/"))).toEqual([]);
    api.scan.status = "queued";
    await button.click();
    await expect(page).toHaveURL(new RegExp(`${RESULT}$`));
    expect(api.count("POST /scans")).toBe(1);
  });
}

test("a reload while the report is written keeps following it, without asking twice", async ({ page, api }) => {
  api.reportToCome = reportOf({ status: "processing", step: "writing", report: null, checks: null });
  await page.goto("/analyses/new");
  await page.getByLabel("Scan file").setInputFiles(scan);
  await page.getByRole("button", { name: "Analyse scan" }).click();
  await expect(page.getByText("Analysis finished. Writing the report")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Analysis finished. Writing the report")).toBeVisible();
  await expect(page.getByRole("list", { name: "Steps", exact: true }).getByRole("listitem")).toHaveCount(5);
  expect(api.count(WRITE)).toBe(1);

  await page.getByRole("button", { name: "View result now" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open report" })).toBeVisible();
  await page.reload(); // and it stays the result
  await expect(page.getByRole("region", { name: "Result" })).toBeVisible();
  expect(api.count(WRITE)).toBe(1);
});

test("the report trail link of a result is for clinicians only", async ({ page, api }) => {
  await page.goto(RESULT);
  await expect(page.getByRole("link", { name: "Report trail" }).last()).toHaveAttribute("href", `/report-trail?analysis=${SCAN_ID}`);
  api.signIn({ role: "researcher" });
  await page.goto(RESULT);
  await expect(page.getByRole("button", { name: "Write report" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Report trail" })).toHaveCount(0);
});
