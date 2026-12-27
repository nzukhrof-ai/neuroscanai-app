import type { Locator, Page } from "@playwright/test";

import { madeUpHistory, SCAN_ID } from "../support/fake-api";
import { reportOf } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The layout of the result, the report and the report trail (D234), in a real browser. What the pages
// do is in results*.spec.ts and report*.spec.ts.

const SIZE = { dims: [40, 48, 20], spacing: [4, 4, 5] } as const;
const RESULT = `/analyses/${SCAN_ID}`;
const REPORT = `${RESULT}/report`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.use3dStudy(SIZE); // with its image and its outline
  api.report = reportOf();
});

const region = (page: Page, name: string) => page.getByRole("region", { name, exact: true });
const box = async (item: Locator) => (await item.boundingBox())!;
const bottom = async (item: Locator) => {
  const { y, height } = await box(item);
  return y + height;
};
const sideways = (page: Page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
const keyImage = (page: Page) => region(page, "Key image").getByRole("img", { name: /^Key image: Axial slice \d+ of 20, with the tumor outline$/ });

for (const colorScheme of ["light", "dark"] as const) {
  test(`result and report, ${colorScheme}: both sides end level, and 1264 px need no sideways scrolling`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width: 1264, height: 800 });
    await page.goto(RESULT);
    await expect(page.getByTestId("mask-layer")).toBeVisible();
    expect(await bottom(region(page, "Image viewer"))).toBeCloseTo(await bottom(region(page, "Next step")), 0);
    await expect(region(page, "Next step").getByRole("link", { name: "Open report" })).toBeVisible();
    expect(await sideways(page)).toBeLessThanOrEqual(0);

    await page.goto(REPORT);
    await expect(keyImage(page)).toBeVisible();
    const card = page.getByRole("article", { name: "Report" }).locator("xpath=ancestor::div[contains(@class, 'rounded-lg')][1]");
    expect(await bottom(region(page, "What the marks mean"))).toBeCloseTo(await bottom(card), 0);
    expect((await box(region(page, "Key image"))).x).toBeLessThan((await box(card)).x);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
  });
}

test("a phone: one below the other, the report before the key image, nothing runs off the side", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(RESULT);
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  expect(await bottom(region(page, "Image viewer"))).toBeLessThan((await box(region(page, "Result"))).y);
  // The button does not cover the picture here.
  expect((await box(page.getByRole("button", { name: "Jump to tumor" }))).y).toBeGreaterThan(await bottom(page.getByTestId("viewport")));
  expect(await sideways(page)).toBeLessThanOrEqual(0);

  await page.goto(REPORT);
  await expect(keyImage(page)).toBeVisible();
  expect(await bottom(page.getByRole("article", { name: "Report" }))).toBeLessThan((await box(region(page, "Key image"))).y);
  expect(await sideways(page)).toBeLessThanOrEqual(0);
});

test("the warning about a missing outline is not covered by the tabs", async ({ page, api, consoleErrors }) => {
  api.scanMask = null;
  await page.goto(RESULT);
  const warning = page.getByRole("alert").filter({ hasText: "The tumor outline is missing from this image" });
  await expect(warning).toBeVisible();
  expect((await box(warning)).y).toBeGreaterThanOrEqual(await bottom(page.getByRole("tablist", { name: "Views" })));
  consoleErrors.length = 0; // the browser logs the 404 of the outline
});

test("the confidence is blue, and in the uncertain colour when uncertain, never the accent", async ({ page, api }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  const bars = page.getByRole("meter", { name: "Model confidence" }).locator("> div");
  await page.goto(RESULT);
  await expect(bars).toHaveCSS("color", "rgb(130, 171, 249)");
  Object.assign(api.scan, { uncertain: "Uncertain \u2014 specialist review recommended" });
  api.scan.facts.tumor_type.uncertain = true;
  await page.reload();
  await expect(bars).toHaveCSS("color", "rgb(251, 191, 36)");
  await expect(page.getByTestId("mask-layer")).toBeVisible();
});

test("no tumor: the bar is blue too, never green", async ({ page, api }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  api.useNoTumor();
  await page.goto(RESULT);
  await expect(page.getByTestId("tumor-type")).toHaveText("No tumor found");
  await expect(page.getByRole("meter", { name: "Model confidence" }).locator("> div")).toHaveCSS("color", "rgb(130, 171, 249)");
  await expect(page.getByTestId("image-layer")).toBeVisible();
});

test("the key image shows the outline without a region, and does not ask for the trail", async ({ page, api }) => {
  await page.goto(REPORT);
  const picture = keyImage(page);
  await expect(picture).toBeVisible();
  const colours = await picture.evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    const count = { cyan: 0, yellow: 0, other: 0 };
    for (let i = 0; i < data.length; i += 4) {
      const [r, g, b] = [data[i]!, data[i + 1]!, data[i + 2]!];
      if (r === 34 && g === 211 && b === 238) count.cyan += 1;
      else if (r === 250 && g === 204 && b === 21) count.yellow += 1;
      else if (r !== g || g !== b) count.other += 1;
    }
    return count;
  });
  expect(colours.cyan).toBeGreaterThan(0);
  expect(colours.yellow).toBeGreaterThan(0);
  expect(colours.other).toBe(0);
  await expect(region(page, "Key image")).not.toContainText(/blue area/i);
  expect(api.count(`GET /scans/${SCAN_ID}/report/trail`)).toBe(0);
  expect(api.count("GET /scans/atlas-regions")).toBe(0);
  expect(api.count(`GET /scans/${SCAN_ID}/report`)).toBe(1);
});

test("a key image that never comes holds nothing up", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(`**/scans/${SCAN_ID}/image`, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto(REPORT);
  await expect(page.getByRole("article", { name: "Report" }).getByText("Location verified").first()).toBeVisible();
  await expect(region(page, "Key image").getByText("Loading the image")).toBeVisible();
  await page.getByRole("button", { name: "Approve report" }).click();
  await expect(page.getByRole("dialog", { name: "Approve report" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Review and edit" }).click();
  await expect(page.getByRole("heading", { name: "Look at these first" })).toBeVisible();
  release();
  await expect(keyImage(page)).toBeVisible();
});

test("the trail: the slice beside the opened sentence, below it on a phone", async ({ page, api }) => {
  const steps = page.getByRole("region", { name: "Report trail" });
  api.history = [{ ...madeUpHistory(3)[2]!, id: SCAN_ID, report: "done" }];
  for (const width of [1264, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto(`/report-trail?analysis=${SCAN_ID}`);
    await steps.getByRole("button", { name: /^5\. Location/ }).click();
    await steps.getByRole("button", { name: /^It involves the frontal lobe\./ }).click();
    const slice = steps.getByRole("img", { name: /^Axial slice/ });
    await expect(slice).toBeVisible();
    const verdict = await box(steps.getByText("Verdict"));
    const picture = await box(slice);
    if (width > 1000) expect(picture.x).toBeGreaterThan(verdict.x + verdict.width);
    else expect(picture.y).toBeGreaterThan(verdict.y);
    expect(await sideways(page)).toBeLessThanOrEqual(0);
    await expect(page.getByRole("link", { name: "Open report" })).toHaveAttribute("href", REPORT);
  }
});
