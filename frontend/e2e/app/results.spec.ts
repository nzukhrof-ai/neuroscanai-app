import type { Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// The results page and the 2D viewer in a real browser: real PNG decoding, gunzip and canvas,
// under the real CSP. The API is fake (D91); live-upload.spec.ts covers the real one.

const SIZE = 128;
const PAGE = `/analyses/${SCAN_ID}`;

/** The colour at a spot of a layer, in image pixels. */
function pixel(page: Page, layer: "image-layer" | "mask-layer", x: number, y: number) {
  return page.getByTestId(layer).evaluate(
    (canvas, [px, py]) =>
      Array.from((canvas as HTMLCanvasElement).getContext("2d")!.getImageData(px!, py!, 1, 1).data),
    [x, y],
  );
}

test.beforeEach(({ api }) => {
  api.signIn();
  api.scanImage = greyPng(headPixels(SIZE), SIZE, SIZE);
  api.scanMask = pngMask(tumorPixels(SIZE), SIZE, SIZE);
});

test("an upload opens its own page, which waits and then shows the result", async ({ page, api }) => {
  api.scan.status = "queued";
  await page.goto("/analyses/new");
  await page.getByLabel("Scan file").setInputFiles({ name: "scan.png", mimeType: "image/png", buffer: api.scanImage! });
  await page.getByRole("button", { name: "Analyse scan" }).click();

  await expect(page).toHaveURL(new RegExp(`${PAGE}$`));
  await expect(page.getByRole("heading", { level: 1, name: "Analysis in progress" })).toBeVisible();
  await expect(page.getByRole("timer")).toHaveText(/^Elapsed time \d+:\d\d$/);
  api.scan.status = "processing";
  await expect(page.getByRole("main").getByText("Analysing the scan").last()).toBeVisible();
  api.scan.status = "done";
  await expect(page.getByText(/^Analysis finished\. (The report is waiting its turn|Writing the report)$/)).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible();
  expect(api.count(`POST /scans/${SCAN_ID}/report`)).toBe(1); // asked for by itself, once (D229)
  await expect(page.getByRole("link", { name: "Open report" })).toBeVisible();

  const result = page.getByRole("region", { name: "Result" });
  await expect(result.getByText("Glioma")).toBeVisible();
  await expect(result.getByText("Decision support only. Not a diagnosis.", { exact: false })).toBeVisible();
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  await expect(page.getByTestId("test-banner")).toHaveCount(0); // the real checker runs (D197)
});

test("the image and the outline are drawn in the right place", async ({ page }) => {
  await page.goto(PAGE);
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  const head = headPixels(SIZE);
  const tumor = tumorPixels(SIZE);
  for (const [x, y] of [[2, 2], [64, 8], [30, 70], [46, 51], [100, 64]] as const) {
    const grey = head[y * SIZE + x]!;
    expect(await pixel(page, "image-layer", x, y)).toEqual([grey, grey, grey, 255]);
    expect((await pixel(page, "mask-layer", x, y))[3]! > 0, `${x},${y}`).toBe(tumor[y * SIZE + x] === 1);
  }
});

test("window and level, zoom, moving and the outline all work, by mouse and keyboard", async ({ page }) => {
  await page.goto(PAGE);
  const viewport = page.getByTestId("viewport");
  const zoom = page.getByTestId("zoom");
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  const before = await pixel(page, "image-layer", 30, 70);
  const box = (await viewport.boundingBox())!;
  const middle = { x: box.x + box.width / 2, y: box.y + box.height / 2 };

  async function drag(x: number, y: number) {
    await page.mouse.move(middle.x, middle.y);
    await page.mouse.down();
    await page.mouse.move(middle.x + x, middle.y + y, { steps: 4 });
    await page.mouse.up();
  }

  await drag(0, -100); // up: brighter
  await expect.poll(async () => (await pixel(page, "image-layer", 30, 70))[0]).toBeGreaterThan(before[0]!);
  await page.mouse.move(middle.x + 5, middle.y); // the drag has ended
  const level = await page.getByRole("slider", { name: "Level" }).inputValue();
  expect(Number(level)).toBeLessThan(100);

  const scrolled = await page.evaluate(() => window.scrollY);
  await page.mouse.wheel(0, -500);
  await expect(zoom).not.toHaveText("1\u00d7");
  // A second step: the image moves only as far as it sticks out, and the viewer is wide (D230).
  await page.mouse.wheel(0, -500);
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled);

  const image = page.getByTestId("image-layer");
  const from = (await image.boundingBox())!;
  await page.getByRole("button", { name: "Move", exact: true }).click();
  await drag(40, 30);
  const to = (await image.boundingBox())!;
  expect(to.x - from.x).toBeCloseTo(40, 0);
  expect(to.y - from.y).toBeCloseTo(30, 0);

  await page.getByRole("button", { name: "Reset view" }).click();
  await expect(zoom).toHaveText("1\u00d7");
  expect(await pixel(page, "image-layer", 30, 70)).toEqual(before);

  await viewport.focus();
  await page.keyboard.press("+");
  await expect(zoom).toHaveText("1.25\u00d7");
  await page.keyboard.press("0");
  await expect(zoom).toHaveText("1\u00d7");

  await page.getByRole("slider", { name: "Outline opacity" }).fill("30");
  await expect(page.getByTestId("mask-layer")).toHaveCSS("opacity", "0.3");
  await page.getByLabel("Show tumor outline").click();
  await expect(page.getByTestId("mask-layer")).toHaveCount(0);
});

test("the viewer stays dark on a light page", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto(PAGE);
  // The frame is dark blue on a light page (D234), the picture itself stays black.
  await expect(page.getByRole("region", { name: "Image viewer" })).toHaveCSS("background-color", "rgb(19, 35, 74)");
  await expect(page.getByTestId("viewport").locator("..")).toHaveCSS("background-color", "rgb(11, 13, 16)");
  await expect(page.getByRole("region", { name: "Result" })).toHaveCSS("background-color", "rgb(255, 255, 255)");
});

test("an access token that expires while waiting is refreshed once, and the page goes on", async ({
  page,
  api,
  allow401,
}) => {
  allow401();
  api.scan.status = "processing";
  await page.goto(PAGE);
  await expect(page.getByRole("timer")).toBeVisible();
  api.expireAccessToken();
  await expect.poll(() => api.count("POST /auth/refresh")).toBe(1);
  api.scan.status = "done";
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  expect(api.count("POST /auth/refresh")).toBe(1);
});
