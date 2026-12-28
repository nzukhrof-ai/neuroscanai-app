import type { Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The 3D view in a real browser (D217), with the drawn head's model.

const SIZE = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;
const PAGE = `/analyses/${SCAN_ID}`;
const MESH = `GET /scans/${SCAN_ID}/mesh`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.use3dStudy(SIZE);
});

interface Seen {
  /** Pixels of each colour (grey: the head), and everything that is not background. */
  cyan: number;
  yellow: number;
  grey: number;
  drawn: number;
}

/** What is on the screen, read from a screenshot: a WebGL canvas cannot be read afterwards. */
async function seen(page: Page): Promise<Seen> {
  const png = (await page.getByTestId("model").screenshot()).toString("base64");
  return page.evaluate(async (data) => {
    const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
    const picture = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
    const canvas = new OffscreenCanvas(picture.width, picture.height);
    const context = canvas.getContext("2d")!;
    context.drawImage(picture, 0, 0);
    const pixels = context.getImageData(0, 0, picture.width, picture.height).data;
    const found = { cyan: 0, yellow: 0, grey: 0, drawn: 0 };
    for (let at = 0; at < pixels.length; at += 4) {
      const [red, green, blue] = [pixels[at]!, pixels[at + 1]!, pixels[at + 2]!];
      if (red + green + blue > 60) found.drawn += 1;
      if (blue > red + 40) found.cyan += 1;
      if (red > blue + 40) found.yellow += 1;
      if (red + green + blue > 60 && Math.abs(red - blue) <= 40) found.grey += 1;
    }
    return found;
  }, png);
}

async function open(page: Page) {
  await page.goto(PAGE);
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByTestId("direction-L")).toBeVisible();
}

async function middleOf(page: Page, letter: string) {
  const box = (await page.getByTestId(`direction-${letter}`).boundingBox())!;
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

test("opens from the feet with left on the right, shows both parts, turns, zooms and resets", async ({ page, api }) => {
  await page.goto(PAGE);
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  expect(api.count(MESH)).toBe(0); // fetched only when it is asked for
  await open(page);

  // The same sides as the axial slices: R left, L right, A top, P bottom.
  const [right, left, front, back] = await Promise.all(["R", "L", "A", "P"].map((name) => middleOf(page, name)));
  expect(right!.x).toBeLessThan(left!.x - 50);
  expect(front!.y).toBeLessThan(back!.y - 50);
  await expect(page.getByTestId("direction-S")).toBeHidden();
  await expect(page.getByTestId("direction-I")).toBeHidden();

  await expect(page.getByRole("checkbox", { name: "Show head outline" })).toBeChecked();
  const first = await seen(page);
  expect(first.cyan).toBeGreaterThan(500); // the core shows through the edema
  expect(first.yellow).toBeGreaterThan(500);
  const legend = page.getByRole("list", { name: "Legend" });
  const volumes = api.scan.analyzer!.volumes!;
  await expect(legend).toContainText(`Tumor core${volumes.tumor_core_ml.toFixed(1)} ml`);
  await expect(legend).toContainText(`Whole tumor${volumes.whole_tumor_ml.toFixed(1)} ml`);

  // Dragging down turns the model until the front faces the viewer with the head at the top.
  const box = (await page.getByTestId("model").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2 + box.height / 4, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByTestId("direction-S")).toBeVisible();
  expect((await middleOf(page, "S")).y).toBeLessThan((await middleOf(page, "I")).y - 50);
  expect((await middleOf(page, "R")).x).toBeLessThan((await middleOf(page, "L")).x - 50);

  await page.getByRole("button", { name: "Reset view" }).click();
  await expect(page.getByTestId("direction-S")).toBeHidden();
  await expect.poll(() => seen(page)).toEqual(first);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, 300);
  await expect.poll(async () => (await seen(page)).drawn).toBeLessThan(first.drawn);
  await page.getByTestId("model-viewport").focus();
  await page.keyboard.press("0");
  for (let press = 0; press < 3; press += 1) await page.keyboard.press("ArrowDown"); // 45 degrees
  await expect(page.getByTestId("direction-S")).toBeVisible();

  // The slices are still there, and the model is not fetched again.
  await page.getByRole("tab", { name: "Slices" }).click();
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByTestId("direction-S")).toBeVisible();
  expect(api.count(MESH)).toBe(1);
});

test("the head is there from the start and can be switched off; its name says brain only on the atlas grid", async ({ page, api }) => {
  await open(page);
  const toggle = page.getByRole("checkbox", { name: "Show head outline" });
  await expect(toggle).toBeChecked();
  const whole = await seen(page);
  await toggle.click();
  // The view steps closer to show the tumor alone, so it gets larger.
  await expect.poll(async () => (await seen(page)).grey).toBeLessThan(whole.grey - 10_000);
  expect((await seen(page)).cyan).toBeGreaterThan(whole.cyan);
  await toggle.click();
  await expect.poll(() => seen(page)).toEqual(whole);

  api.useMesh(SIZE, "brain");
  await page.reload();
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByRole("checkbox", { name: "Show brain outline" })).toBeChecked();
});

test("the colours are those of the legend, the head fills the window, and no letter lies on it (D236)", async ({ page }) => {
  await open(page);
  const png = (await page.getByTestId("model").screenshot()).toString("base64");
  const at = await page.getByTestId("model-viewport").evaluate((viewport) => {
    const frame = viewport.getBoundingClientRect();
    return [...viewport.querySelectorAll("[data-testid^=direction-]:not([hidden])")].map((letter) => {
      const { x, y, width, height } = letter.getBoundingClientRect();
      return { x: x + width / 2 - frame.x, y: y + height / 2 - frame.y };
    });
  });
  const found = await page.evaluate(
    async ({ data, at }) => {
      const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
      const picture = await createImageBitmap(new Blob([bytes], { type: "image/png" }));
      const canvas = new OffscreenCanvas(picture.width, picture.height);
      const context = canvas.getContext("2d")!;
      context.drawImage(picture, 0, 0);
      const { data: pixels } = context.getImageData(0, 0, picture.width, picture.height);
      const rgb = (x: number, y: number) => {
        const i = (Math.round(y) * picture.width + Math.round(x)) * 4;
        return [pixels[i]!, pixels[i + 1]!, pixels[i + 2]!] as const;
      };
      const drawn = (x: number, y: number) => rgb(x, y).reduce((a, b) => a + b) > 60;
      let [top, bottom, cyan, yellow] = [picture.height, 0, 0, 0];
      for (let y = 0; y < picture.height; y += 1) {
        for (let x = 0; x < picture.width; x += 1) {
          const [r, g, b] = rgb(x, y);
          if (Math.abs(r - 34) < 30 && Math.abs(g - 211) < 30 && Math.abs(b - 238) < 30) cyan += 1;
          if (Math.abs(r - 250) < 30 && Math.abs(g - 204) < 30 && b < 60) yellow += 1;
          // Away from the letters, whose own pixels are drawn too.
          if (drawn(x, y) && at.every((letter) => Math.hypot(letter.x - x, letter.y - y) > 14)) {
            top = Math.min(top, y);
            bottom = Math.max(bottom, y);
          }
        }
      }
      // A ring just outside each letter's own box.
      const touched = at.filter(({ x, y }) =>
        Array.from({ length: 24 }, (_, i) => (i / 24) * 2 * Math.PI).some((turn) => drawn(x + 15 * Math.cos(turn), y + 15 * Math.sin(turn))),
      );
      return { share: (bottom - top) / picture.height, cyan, yellow, letters: at.length, touched: touched.length };
    },
    { data: png, at },
  );
  expect(found.letters).toBe(4);
  expect(found.touched).toBe(0);
  expect(found.share).toBeGreaterThan(0.7);
  expect(found.cyan).toBeGreaterThan(200);
  expect(found.yellow).toBeGreaterThan(200);
});

test("without WebGL the page says so, and the slices keep working", async ({ page, api }) => {
  await page.addInitScript(() => {
    const original = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function (this: HTMLCanvasElement, kind: string, ...rest: unknown[]) {
      return kind.startsWith("webgl") ? null : Reflect.apply(original, this, [kind, ...rest]);
    } as typeof original;
  });
  await page.goto(PAGE);
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(
    page.getByText("Open this page in a browser with 3D graphics turned on to rotate the model."),
  ).toBeVisible();
  expect(api.count(MESH)).toBe(0);
  await page.getByRole("tab", { name: "Slices" }).click();
  await expect(page.getByTestId("mask-layer")).toBeVisible();
});

test("no letters without a recorded orientation; no 3D view without a tumor or for a 2D image", async ({ page, api }) => {
  api.useNoOrientation();
  await page.goto(PAGE);
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByRole("list", { name: "Legend" })).toBeVisible();
  await expect(page.getByTestId(/^direction-/)).toHaveCount(0);

  api.useNoTumor();
  await page.reload();
  await expect(page.getByTestId("image-layer")).toBeVisible();
  await expect(page.getByRole("tab")).toHaveCount(0);
});

test("a scan from before the 3D view: a short message", async ({ page, api, consoleErrors }) => {
  api.scanMesh = null;
  await page.goto(PAGE);
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByText(/^There is no 3D model for this scan yet\./)).toBeVisible();
  // The browser logs the 404 itself; nothing else may be there.
  expect(consoleErrors.splice(0)).toEqual([expect.stringMatching(/status of 404/)]);
});
