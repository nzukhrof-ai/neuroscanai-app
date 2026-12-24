import type { Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { TUMOR_3D } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// The slice viewer in a real browser, with a drawn head in thick slices (D91: the API is fake).

const SIZE = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;
const PAGE = `/analyses/${SCAN_ID}`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.use3dScan(SIZE);
});

/** The middle of the outline as shares of the image, from its top left corner. */
function outlineCentre(page: Page) {
  return page.getByTestId("mask-layer").evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    let [x, y, count] = [0, 0, 0];
    for (let i = 0; i < canvas.width * canvas.height; i += 1) {
      if (data[i * 4 + 3] === 0) continue;
      x += ((i % canvas.width) + 0.5) / canvas.width;
      y += (Math.floor(i / canvas.width) + 0.5) / canvas.height;
      count += 1;
    }
    return { x: x / count, y: y / count };
  });
}

test("three planes, in their real proportions, with the tumor on the side the letters say", async ({ page }) => {
  await page.goto(PAGE);
  const [right, front, top] = TUMOR_3D;
  const planes = [
    { name: "Axial", letters: "RLAP", ratio: 40 / 48, x: right, y: front },
    { name: "Coronal", letters: "RLSI", ratio: 40 / 50, x: right, y: top },
    { name: "Sagittal", letters: "APSI", ratio: 48 / 50, x: front, y: top },
  ];
  for (const { name, letters, ratio, x, y } of planes) {
    await page.getByRole("button", { name, exact: true }).click();
    await expect(page.getByRole("img", { name: new RegExp(`^${name} slice .*, with the tumor outline$`) })).toBeVisible();
    const box = (await page.getByTestId("image-layer").boundingBox())!;
    expect(box.width / box.height).toBeCloseTo(ratio, 1);
    const shown = await Promise.all(
      ["left", "right", "top", "bottom"].map((edge) => page.getByTestId(`letter-${edge}`).textContent()),
    );
    expect(shown.join("")).toBe(letters);
    const centre = await outlineCentre(page);
    expect(Math.abs(centre.x - x), `${name}, across`).toBeLessThan(0.03);
    expect(Math.abs(centre.y - y), `${name}, down`).toBeLessThan(0.03);
  }
});

test("slider, wheel and keyboard go through the slices; jump to tumor comes back", async ({ page }) => {
  await page.goto(PAGE);
  const slice = page.getByTestId("slice");
  const viewport = page.getByTestId("viewport");
  await expect(slice).toHaveText(/ of 20$/);
  const start = (await slice.textContent())!;
  const picture = () => page.getByTestId("image-layer").evaluate((c) => (c as HTMLCanvasElement).toDataURL());
  const before = await picture();

  await viewport.hover();
  const scrolled = await page.evaluate(() => window.scrollY);
  await page.mouse.wheel(0, -100);
  await expect(slice).toHaveText(`${parseInt(start) + 1} of 20`);
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled);
  await expect.poll(picture).not.toBe(before);

  await viewport.focus();
  await page.keyboard.press("ArrowDown");
  await expect(slice).toHaveText(start);
  await page.keyboard.press("End");
  await expect(slice).toHaveText("20 of 20");
  await page.getByRole("slider", { name: "Slice" }).fill("2");
  await expect(slice).toHaveText("2 of 20");

  await page.getByRole("button", { name: "Jump to tumor" }).click();
  await expect(slice).toHaveText(start);
  await expect.poll(picture).toBe(before);

  // Ctrl and the wheel zoom the image, not the page.
  await viewport.hover();
  await page.keyboard.down("Control");
  await page.mouse.wheel(0, -300);
  await page.keyboard.up("Control");
  await expect(page.getByTestId("zoom")).not.toHaveText("1\u00d7");
  await expect(slice).toHaveText(start);
  await page.getByRole("button", { name: "Reset view" }).click();
  await expect(page.getByTestId("zoom")).toHaveText("1\u00d7");

  await page.getByRole("slider", { name: "Outline opacity" }).fill("30");
  await expect(page.getByTestId("mask-layer")).toHaveCSS("opacity", "0.3");
  await page.getByLabel("Show tumor outline").click();
  await expect(page.getByTestId("mask-layer")).toHaveCount(0);
});

test("a file without a recorded orientation: no letters and no side, but the outline and volume", async ({
  page,
  api,
}) => {
  api.useNoOrientation();
  await page.goto(PAGE);
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  await expect(page.getByTestId(/^letter-/)).toHaveCount(0);
  await expect(page.getByText("This file does not record its orientation, so location cannot be verified.")).toBeVisible();
  const result = page.getByRole("region", { name: "Result" });
  await expect(result.getByText("Cannot verify")).toHaveCount(2);
  await expect(result.getByText(/ ml$/)).toBeVisible();
});

test("no tumor: the middle slice, and no outline controls", async ({ page, api }) => {
  api.useNoTumor();
  await page.goto(PAGE);
  await expect(page.getByTestId("slice")).toHaveText("11 of 20");
  await expect(page.getByText("No tumor found, so there is no outline.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Jump to tumor" })).toHaveCount(0);
  expect(api.count(`GET /scans/${SCAN_ID}/mask`)).toBe(0);
});

/** How many pixels of the outline are cyan (tumor core) and yellow (edema). */
function coloursOf(page: Page) {
  return page.getByTestId("mask-layer").evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    let [core, edema] = [0, 0];
    for (let at = 0; at < data.length; at += 4) {
      if (data[at + 3]! < 255) continue;
      if (data[at]! > data[at + 2]!) edema += 1;
      else core += 1;
    }
    return { core, edema };
  });
}

test("a 3D study: T1C and T2, and tumor core and edema in two colours, each switched on its own", async ({ page, api }) => {
  api.use3dStudy(SIZE);
  await page.goto(PAGE);
  await expect(page.getByRole("img", { name: /^T1C, Axial slice .* the tumor core and the edema$/ })).toBeVisible();
  const both = await coloursOf(page);
  expect(both.core).toBeGreaterThan(0);
  expect(both.edema).toBeGreaterThan(0);
  await page.getByRole("checkbox", { name: "Edema" }).click();
  await expect.poll(() => coloursOf(page)).toEqual({ core: both.core, edema: 0 });
  await page.getByRole("checkbox", { name: "Edema" }).click();
  await page.getByRole("checkbox", { name: "Tumor core" }).click();
  await expect.poll(async () => (await coloursOf(page)).core).toBe(0);

  const picture = () => page.getByTestId("image-layer").evaluate((c) => (c as HTMLCanvasElement).toDataURL());
  const t1c = await picture();
  expect(api.count(`GET /scans/${SCAN_ID}/image/t2`)).toBe(0);
  await page.getByRole("button", { name: "T2", exact: true }).click();
  await expect(page.getByRole("img", { name: /^T2, Axial slice/ })).toBeVisible();
  await expect.poll(picture).not.toBe(t1c);
  await page.getByRole("button", { name: "T1C", exact: true }).click();
  await expect.poll(picture).toBe(t1c);
  expect(api.count(`GET /scans/${SCAN_ID}/image/t2`)).toBe(1);

  await expect(page.getByTestId("classification")).toHaveText("Most likely glioma (93%); meningioma also possible (6%).");
  await expect(page.getByText(/nnunet|setting B|left-right mirroring/i)).toHaveCount(0);
});

test("plays the slices from the keyboard and stops at the last one", async ({ page, api }) => {
  api.use3dStudy(SIZE);
  await page.goto(PAGE);
  const slice = page.getByTestId("slice");
  await page.getByRole("slider", { name: "Slice" }).fill("12");
  await page.getByRole("button", { name: "Play slices" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("button", { name: "Pause slices" })).toBeFocused();
  await expect(slice).toHaveText("20 of 20");
  await expect(page.getByRole("button", { name: "Play slices" })).toBeFocused();
  await page.getByTestId("viewport").focus();
  const scrolled = await page.evaluate(() => window.scrollY);
  await page.keyboard.press("Space"); // from the start again
  await expect(page.getByRole("button", { name: "Pause slices" })).toBeVisible();
  await page.keyboard.press("Space");
  await expect(page.getByRole("button", { name: "Play slices" })).toBeVisible();
  await expect(slice).not.toHaveText("20 of 20");
  expect(await page.evaluate(() => window.scrollY)).toBe(scrolled);
});
