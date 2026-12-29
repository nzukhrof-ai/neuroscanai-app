import type { Page } from "@playwright/test";

import { type FakeApi, madeUpHistory, SCAN_ID } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The dashboard with the latest 3D scan (D231). Made-up patients only.

const NOTE = "Illustration, not this patient's scan";
const PATIENT = { name: "Test Patient 0027", patient_id: "TEST-0027", unreadable: false };

test.beforeEach(({ api }) => {
  api.signIn();
  api.history = madeUpHistory(8);
  api.use3dStudy({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] });
  api.latest3d = { scan: api.scan, patient: PATIENT };
});

const card = (page: Page) => page.getByRole("region", { name: "Latest 3D scan" });
const imageCalls = (api: FakeApi) => api.calls.filter((call) => /^GET \/scans\/[^/]+\/(image|mask|t2)/.test(call));

for (const colorScheme of ["light", "dark"] as const) {
  for (const width of [1440, 390]) {
    test(`everything is there, ${colorScheme}, ${width} px`, async ({ page }) => {
      await page.emulateMedia({ colorScheme });
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/");
      await expect(card(page).getByText("Test Patient 0027, ID TEST-0027")).toBeVisible();
      await expect(card(page).getByText(NOTE)).toBeVisible();
      await expect(card(page).getByRole("meter", { name: "Model confidence" })).toBeVisible();
      await expect(card(page).getByRole("link", { name: "Open result" })).toHaveAttribute("href", `/analyses/${SCAN_ID}`);
      await expect(page.getByText(/Referred by/)).toHaveCount(0);
      await expect(page.getByRole("region", { name: "Account" }).getByRole("listitem")).toHaveCount(3);
      await expect(page.getByText("Decision support only. Not a diagnosis.")).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    });
  }
}

test("the patient's slices are loaded only after a click, and once", async ({ page, api }) => {
  await page.goto("/");
  await expect(card(page).getByText(NOTE)).toBeVisible();
  expect(imageCalls(api)).toEqual([]);

  await card(page).getByRole("button", { name: "Show the axial slice of this scan" }).click();
  await expect(card(page).getByRole("img", { name: /^Axial slice \d+ of 26 of this patient's scan, with the tumor outline$/ })).toBeVisible();
  await expect(card(page).getByText(NOTE)).toHaveCount(0);
  const asked = imageCalls(api).length;
  expect(asked).toBeGreaterThan(0);

  await card(page).getByRole("button", { name: "Show the sagittal slice of this scan" }).click();
  await expect(card(page).getByRole("img", { name: /^Sagittal slice \d+ of 40 / })).toBeVisible();
  await card(page).getByRole("button", { name: "Show the brain illustration" }).click();
  await expect(card(page).getByText(NOTE)).toBeVisible();
  expect(imageCalls(api)).toHaveLength(asked);
});

test("the brain turns, stops with the button, and follows the keyboard and the pointer", async ({ page }) => {
  await page.goto("/");
  const brain = card(page).getByRole("slider", { name: "Turn the brain illustration" });
  const frame = async () => Number(await brain.getAttribute("data-frame"));
  await expect.poll(frame).toBeGreaterThan(1);
  await card(page).getByRole("button", { name: "Pause the turning brain" }).press("Enter");
  const start = await frame();
  await page.waitForTimeout(400);
  expect(await frame()).toBe(start);

  await brain.press("ArrowRight");
  expect(await frame()).toBe((start + 1) % 72);
  const box = (await brain.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2 + 60, box.y + box.height / 2);
  await page.mouse.up();
  expect(await frame()).toBe((start + 11) % 72);
});

test("the brain stands still for people who asked for reduced motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(card(page).getByRole("button", { name: "Turn the brain" })).toBeVisible();
  await page.waitForTimeout(400);
  await expect(card(page).getByRole("slider")).toHaveAttribute("data-frame", "0");
});

test("no 3D scan yet, and one patient's damaged details, leave the rest as it is", async ({ page, api }) => {
  api.latest3d = null;
  api.damagedPatients.add(api.history[1]!.id);
  await page.goto("/");
  await expect(card(page).getByText("No finished 3D scan yet.")).toBeVisible();
  const patients = page.getByRole("table", { name: "Recent analyses" }).getByRole("rowheader");
  await expect(patients).toHaveText(["Test Patient 0008TEST-0008", "Could not be read", "Test Patient 0006TEST-0006", "Not provided", "Test Patient 0004TEST-0004"]);
});

test("the two-factor tip is closed once and stays closed (D250)", async ({ page, api }) => {
  api.user.suggest_two_factor = true;
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Turn on two-factor (recommended)" })).toBeVisible();
  await page.getByRole("button", { name: "Do not show this again" }).click();
  await expect(page.getByText("Turn on two-factor (recommended)")).toHaveCount(0);
  await expect.poll(() => api.count("POST /auth/me/dismiss-two-factor-tip")).toBe(1);
  await page.reload();
  await expect(card(page)).toBeVisible();
  await expect(page.getByText("Turn on two-factor (recommended)")).toHaveCount(0);
});
