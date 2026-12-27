import type { Locator, Page } from "@playwright/test";

import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { reportOf } from "../support/synthetic-report";
import { SCAN_ID } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The layout of New analysis and the pages after it (D233), in a real browser. What the pages do is in
// upload, series, flow and results-states.

const scan = { name: "scan.png", mimeType: "image/png", buffer: greyPng(headPixels(64), 64, 64) };
const RESULT = `/analyses/${SCAN_ID}`;
const boxOf = async (locator: Locator) => (await locator.boundingBox())!;
const middle = ({ y, height }: { y: number; height: number }) => y + height / 2;
const fits = async (page: Page, width: number) =>
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);

test("New analysis: two cards side by side, one column on a phone", async ({ page, api }) => {
  api.signIn();
  await page.goto("/analyses/new");
  const upload = page.getByRole("heading", { level: 2, name: "Upload" });
  const patient = page.getByRole("region", { name: "Patient details (optional now)" });
  for (const mode of ["2D image", "3D study (T1C + T2)"]) {
    await page.getByRole("radio", { name: mode }).click();
    await page.setViewportSize({ width: 1440, height: 900 });
    expect((await boxOf(patient)).x).toBeGreaterThan((await boxOf(upload)).x + 500);
    expect((await boxOf(patient)).y).toBeLessThan((await boxOf(upload)).y);
    await page.setViewportSize({ width: 390, height: 780 });
    expect((await boxOf(patient)).y).toBeGreaterThan((await boxOf(upload)).y);
    await fits(page, 390);
  }
});

test("during the upload the bar has the progress, the amount and Cancel upload in one row", async ({ page, api }) => {
  api.signIn();
  // An upload that stands still half way.
  await page.addInitScript(() => {
    XMLHttpRequest.prototype.send = function () {
      const half = { lengthComputable: true, loaded: 3_100_000, total: 6_000_000 };
      setTimeout(() => this.upload.dispatchEvent(new ProgressEvent("progress", half)), 20);
    };
  });
  await page.goto("/analyses/new");
  await page.getByLabel("Scan file").setInputFiles(scan);
  await page.getByRole("button", { name: "Analyse scan" }).click();
  const bar = page.getByRole("region", { name: "Analyse" });
  const progress = bar.getByRole("progressbar");
  const cancel = bar.getByRole("button", { name: "Cancel upload" });
  await expect(cancel).toBeInViewport({ ratio: 1 });
  await expect(bar.getByRole("status")).toHaveText("Uploading");
  await expect(bar.getByTestId("chosen")).toContainText("scan.png");
  expect(Math.abs(middle(await boxOf(progress)) - middle(await boxOf(cancel)))).toBeLessThan(3);
  expect(Math.abs(middle(await boxOf(bar.getByText(/ MB of /))) - middle(await boxOf(cancel)))).toBeLessThan(3);
  await page.setViewportSize({ width: 390, height: 780 });
  await expect(cancel).toBeInViewport({ ratio: 1 });
  await fits(page, 390);
  await cancel.click();
  await expect(bar.getByRole("status")).toHaveText("Upload cancelled.");
});

test("Choose series: the choice is beside the list, and after it on a phone", async ({ page, api }) => {
  api.signIn().use3dStudy({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] }).useSeries(scan.buffer);
  await page.goto(RESULT);
  const list = page.getByRole("list", { name: "Series" });
  const choice = page.getByRole("region", { name: "Your choice" });
  await expect(choice.getByRole("button")).toHaveText(["Continue with these series", "Delete scan"]);
  await expect(choice.getByText(/the whole upload is deleted at \d\d:\d\d\./)).toBeVisible();
  const [left, right] = [await boxOf(list), await boxOf(choice)];
  expect(right.x).toBeGreaterThan(left.x + left.width);
  expect(Math.abs(right.y - left.y)).toBeLessThan(2);
  await page.setViewportSize({ width: 390, height: 780 });
  const above = await boxOf(list);
  expect((await boxOf(choice)).y).toBeGreaterThanOrEqual(above.y + above.height);
  await fits(page, 390);
});

for (const picture of ["loads", "fails", "never answers"] as const) {
  test(`a running analysis is complete when the picture of the brain ${picture}`, async ({ page, api, consoleErrors }) => {
    api.signIn();
    api.scanImage = scan.buffer;
    api.scanMask = pngMask(tumorPixels(64), 64, 64);
    api.reportToCome = reportOf({ status: "processing", step: "writing", report: null, checks: null });
    let asked = 0;
    await page.route(/brain-turn/, async (route) => {
      asked += 1;
      if (picture === "loads") await route.continue();
      else if (picture === "fails") await route.abort();
    });
    await page.goto("/analyses/new");
    await page.getByLabel("Patient name").fill("Test Patient 001");
    await page.getByLabel("Scan file").setInputFiles(scan);
    await page.getByRole("button", { name: "Analyse scan" }).click();

    await expect(page.getByText("Analysis finished. Writing the report")).toBeVisible();
    await expect(page.getByRole("list", { name: "Steps", exact: true }).getByRole("listitem")).toHaveCount(5);
    await expect(page.getByText("Illustration, not this patient's scan")).toBeVisible();
    await expect(page.getByRole("button", { name: "Pause the turning brain" })).toBeVisible();
    await expect(page.getByRole("main")).not.toContainText("Test Patient");
    expect(asked).toBeGreaterThan(0);

    const now = page.getByRole("button", { name: "View result now" });
    const brain = await boxOf(page.getByRole("region", { name: "Brain illustration" }));
    const button = await boxOf(now);
    expect(button.x).toBeGreaterThan(brain.x + brain.width);
    expect(Math.abs(button.y + button.height - brain.y - brain.height), "both sides end level").toBeLessThan(2);
    await page.setViewportSize({ width: 390, height: 780 });
    await fits(page, 390);
    await now.click();
    await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible();
    const failed = consoleErrors.splice(0); // only the picture itself, when it fails
    if (picture === "fails") expect(failed.every((text) => /ERR_FAILED/.test(text))).toBe(true);
    else expect(failed).toEqual([]);
  });
}
