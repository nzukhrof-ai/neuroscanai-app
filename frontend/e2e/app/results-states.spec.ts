import type { Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// The results page when something is not as usual: refused scans, damaged files, a phone-sized
// window, and no mouse.

const SIZE = 128;
const HEAD_3D = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;
const PAGE = `/analyses/${SCAN_ID}`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.scanImage = greyPng(headPixels(SIZE), SIZE, SIZE);
  api.scanMask = pngMask(tumorPixels(SIZE), SIZE, SIZE);
});

test("rejected and failed scans give the reason, no result and no image", async ({ page, api }) => {
  const cases = [
    ["rejected", "Scan not accepted", "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination."],
    ["failed", "Analysis failed", "Reading the file took too long. Try again, or upload a smaller series."],
  ] as const;
  for (const [status, heading, error] of cases) {
    Object.assign(api.scan, { status, error, facts: null });
    await page.goto(PAGE);
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
    await expect(page.getByText(error)).toBeVisible();
    await expect(page.getByRole("region", { name: "Result" })).toHaveCount(0);
  }
  expect(api.count(`GET /scans/${SCAN_ID}/image`)).toBe(0);
  await page.getByRole("main").getByRole("link", { name: "New analysis" }).click();
  await expect(page).toHaveURL(/\/analyses\/new$/);
});

test("a skull-stripped image: the reason and the image itself, no result and no outline", async ({ page, api }) => {
  const error =
    "This image appears skull-stripped. The 2D models were trained on images that include the skull. Please upload the 3D scan, or have a specialist review it.";
  Object.assign(api.scan, { status: "rejected", error, refusal: "skull_stripped", facts: null, analyzer: null });
  await page.goto(PAGE);
  await expect(page.getByRole("heading", { level: 1, name: "Scan not accepted" })).toBeVisible();
  await expect(page.getByText(error)).toBeVisible();
  await expect(page.getByTestId("image-layer")).toBeVisible();
  await expect(page.getByRole("main").getByText("Not a diagnosis", { exact: false })).toBeVisible();
  await expect(page.getByRole("region", { name: "Result" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Write report" })).toHaveCount(0);
  expect(api.count(`GET /scans/${SCAN_ID}/mask`)).toBe(0);
});

test("a 3D study that does not look like a brain: the reason and its slices, no result and no outline (D249)", async ({ page, api }) => {
  api.use3dStudy({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] });
  const error = "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination.";
  Object.assign(api.scan, { status: "rejected", error, refusal: "not_brain_mri", facts: null });
  await page.goto(PAGE);
  await expect(page.getByRole("heading", { level: 1, name: "Scan not accepted" })).toBeVisible();
  await expect(page.getByText(error)).toBeVisible();
  await expect(page.getByTestId("image-layer").first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Result" })).toHaveCount(0);
  expect(api.count(`GET /scans/${SCAN_ID}/mask`)).toBe(0);
});

test("a suspected tumor that could not be outlined: uncertain, no type, no confidence", async ({ page, api }) => {
  const reason = "A tumor is suspected but could not be outlined, so its type cannot be determined.";
  Object.assign(api.scan, { uncertain: "Uncertain \u2014 specialist review recommended", uncertain_reason: reason });
  Object.assign(api.scan.facts, {
    tumor_type: { label: "cannot_determine", confidence: null, uncertain: true },
    mask_file: null,
  });
  await page.goto(PAGE);
  await expect(page.getByTestId("tumor-type")).toHaveText("Tumor suspected, type not determined");
  await expect(page.getByText(reason)).toBeVisible();
  await expect(page.getByRole("meter")).toHaveCount(0);
  await expect(page.getByTestId("image-layer")).toBeVisible();
  await expect(page.getByTestId("mask-layer")).toHaveCount(0);
  await expect(page.getByTestId("no-outline")).toBeVisible();
});

test("checks that disagree: the headline, no percentage of confidence, and the outline", async ({ page, api }) => {
  const headline = "Checks disagree: possible abnormal area. Specialist review required.";
  Object.assign(api.scan, {
    uncertain: "Uncertain \u2014 specialist review recommended",
    uncertain_reason: "The two checks disagree.",
    checks_disagree: { headline, resembles: "Outline resembles: pituitary" },
  });
  Object.assign(api.scan.facts, { tumor_type: { label: "pituitary", confidence: 0.98, uncertain: true } });
  await page.goto(PAGE);
  await expect(page.getByTestId("tumor-type")).toHaveText(headline);
  await expect(page.getByTestId("resembles")).toHaveText("Outline resembles: pituitary");
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  await expect(page.getByRole("meter")).toHaveCount(0);
  await expect(page.getByRole("main")).not.toContainText("98%");
});

test("an address that is no scan id is not found, and never reaches the API", async ({ page, api }) => {
  await page.goto("/analyses/not-a-scan");
  await expect(page.getByRole("heading", { level: 1, name: "Scan not found" })).toBeVisible();
  expect(api.calls.filter((call) => call.includes("/scans/not-a-scan"))).toEqual([]);
});

for (const kind of ["2D", "3D"] as const) {
  test(`damaged files, ${kind}: a missing outline is reported, a broken image can be loaded again`, async ({
    page,
    api,
  }) => {
    if (kind === "3D") api.use3dScan(HEAD_3D);
    const [image, mask] = [api.scanImage!, api.scanMask!];

    api.scanMask = mask.subarray(0, mask.length - 20); // cut off
    await page.goto(PAGE);
    await expect(page.getByText("The tumor outline is missing from this image")).toBeVisible();
    await expect(page.getByTestId("image-layer")).toBeVisible();
    await expect(page.getByText("No tumor found")).toHaveCount(0);

    api.scanMask = mask;
    api.scanImage = image.subarray(0, image.length >> 1);
    await page.reload();
    await expect(page.getByText(/The image could not be shown/)).toBeVisible();
    await expect(page.getByRole("region", { name: "Result" }).getByText("Glioma")).toBeVisible();
    api.scanImage = image;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByTestId("mask-layer")).toBeVisible();
  });
}

test("a phone-sized window: nothing runs off the side, in 2D and 3D", async ({ page, api }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const sideways = () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  await page.goto(PAGE);
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  expect(await sideways()).toBeLessThanOrEqual(0);

  api.use3dScan(HEAD_3D);
  await page.reload();
  await expect(page.getByTestId("slice")).toBeVisible();
  expect(await sideways()).toBeLessThanOrEqual(0);
  const viewer = (await page.getByRole("region", { name: "Image viewer" }).boundingBox())!;
  for (const name of ["Jump to tumor", "Sagittal", "Reset view"]) {
    const button = (await page.getByRole("button", { name }).boundingBox())!;
    expect(button.x + button.width, name).toBeLessThanOrEqual(viewer.x + viewer.width);
  }
  const result = page.getByRole("region", { name: "Result" });
  await expect(result.getByText("Not a diagnosis", { exact: false })).toBeVisible();
});

/** Presses Tab until the wanted element has the focus. */
async function tabTo(page: Page, name: string, isFocused: () => Promise<boolean>) {
  for (let i = 0; i < 60; i += 1) {
    if (await isFocused()) return;
    await page.keyboard.press("Tab");
  }
  throw new Error(`Tab never reaches: ${name}`);
}

test("the 3D viewer works without a mouse", async ({ page, api }) => {
  api.use3dScan(HEAD_3D);
  await page.goto(PAGE);
  const slice = page.getByTestId("slice");
  await expect(slice).toBeVisible();
  const reach = (name: string, target: ReturnType<Page["getByRole"]>) =>
    tabTo(page, name, () => target.evaluate((element) => element === document.activeElement));

  const coronal = page.getByRole("button", { name: "Coronal" });
  await reach("Coronal", coronal);
  await page.keyboard.press("Enter");
  await expect(coronal).toHaveAttribute("aria-pressed", "true");
  const tumor = (await slice.textContent())!;

  await reach("image", page.getByTestId("viewport"));
  await page.keyboard.press("Home");
  await expect(slice).toHaveText("1 of 48");
  await reach("slice slider", page.getByRole("slider", { name: "Slice" }));
  await page.keyboard.press("ArrowRight");
  await expect(slice).toHaveText("2 of 48");

  const jump = page.getByRole("button", { name: "Jump to tumor" });
  for (let i = 0; i < 5 && !(await jump.evaluate((e) => e === document.activeElement)); i += 1) {
    await page.keyboard.press("Shift+Tab");
  }
  await page.keyboard.press("Enter");
  await expect(slice).toHaveText(tumor);
});
