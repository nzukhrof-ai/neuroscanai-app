import type { Page } from "@playwright/test";

import { PASSWORD } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The pages before sign-in (D235): the picture beside the form, and what is loaded for it.

const DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";
const SLOGAN = "Brain MRI analysis, with every report checked against the tumor outline";
const TURNING_FILE = /brain-turn[^/]*\.webp/;
const picture = (page: Page) => page.getByRole("complementary", { name: "Brain illustration" });
const still = (page: Page) => picture(page).locator("img");
const pause = (page: Page) => page.getByRole("button", { name: "Pause the turning brain" });

/** The names of the pictures the page asks for. */
function watchPictures(page: Page): string[] {
  const asked: string[] = [];
  page.on("request", (request) => {
    const name = /brain-(still|turn)/.exec(request.url())?.[0];
    if (name) asked.push(name);
  });
  return asked;
}

async function stillIsDrawn(page: Page) {
  await expect.poll(() => still(page).evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth)).toBe(480);
}

async function signIn(page: Page, email: string) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: /^Good / })).toBeVisible();
}

test.beforeEach(({ api, allow401 }) => {
  void api; // answers "who is signed in?" in every test: without it that is a 404
  allow401(); // nobody is signed in
});

test("the form and the still picture come first, the brain turns when its file is here", async ({ page }) => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(TURNING_FILE, async (route) => {
    await held;
    await route.continue();
  });
  const asked = watchPictures(page);
  await page.goto("/sign-in"); // waits for the page's "load": the held file is not part of it
  await expect(page.getByLabel("Email")).toBeEditable();
  await expect(picture(page)).toContainText(SLOGAN);
  await expect(page.getByRole("contentinfo")).toHaveText(DISCLAIMER);
  await stillIsDrawn(page);
  await expect.poll(() => asked).toEqual(["brain-still", "brain-turn"]);
  await expect(pause(page)).toHaveCount(0);

  await page.getByLabel("Email").fill("typed@example.com");
  const before = (await picture(page).getByText(SLOGAN).boundingBox())!;
  release();
  await expect(pause(page)).toBeVisible();
  await expect(still(page)).toHaveCount(0);
  await expect(page.getByLabel("Email")).toHaveValue("typed@example.com");
  expect((await picture(page).getByText(SLOGAN).boundingBox())!.y, "nothing jumps").toBeCloseTo(before.y, 0);

  await pause(page).click();
  const brain = page.getByRole("slider", { name: "Turn the brain illustration" });
  const frame = await brain.getAttribute("data-frame");
  await page.waitForTimeout(400);
  expect(await brain.getAttribute("data-frame")).toBe(frame);

  // Create an account has the same turning brain, without loading it again.
  await page.getByRole("link", { name: "Create one" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Create an account" })).toBeVisible();
  await expect(brain).toBeVisible();
  expect(asked).toEqual(["brain-still", "brain-turn"]);
});

for (const [how, body] of [["never arrives", null], ["is broken", "not a picture"]] as const) {
  test(`the still picture stays and the form works when the turning one ${how}`, async ({ page, api }) => {
    await page.route(TURNING_FILE, (route) =>
      body === null ? undefined : route.fulfill({ status: 200, contentType: "image/webp", body }),
    );
    const asked = watchPictures(page);
    await page.goto("/sign-in");
    await expect.poll(() => asked).toContain("brain-turn");
    await stillIsDrawn(page);
    await expect(pause(page)).toHaveCount(0);
    await signIn(page, api.user.email);
  });
}

test("reduced motion: the brain stands still until its button is pressed", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/sign-up");
  const turn = page.getByRole("button", { name: "Turn the brain" });
  const brain = page.getByRole("slider", { name: "Turn the brain illustration" });
  await expect(turn).toBeVisible();
  await page.waitForTimeout(400);
  await expect(brain).toHaveAttribute("data-frame", "0");
  await turn.click();
  await expect(brain).not.toHaveAttribute("data-frame", "0");
});

test("a phone gets only the form, and loads no picture", async ({ page }) => {
  const asked = watchPictures(page);
  for (const width of [320, 390, 999]) {
    await page.setViewportSize({ width, height: 844 });
    for (const address of ["/sign-in", "/sign-up"]) {
      await page.goto(address);
      await expect(page.getByLabel("Email")).toBeVisible();
      await expect(picture(page)).toBeHidden();
      await expect(page.getByRole("contentinfo")).toHaveText(DISCLAIMER);
      await page.waitForTimeout(300);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  }
  expect(asked).toEqual([]);
});

test("the other signed-out pages have the still picture only; the privacy notice has none", async ({ page }) => {
  const asked = watchPictures(page);
  for (const address of [
    "/sign-in/code", "/forgot-password", "/reset-password", "/check-email", "/verify-email",
    "/sign-in/google/link", "/sign-up/google",
  ]) {
    await page.goto(address);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(picture(page), address).toContainText(SLOGAN);
    await expect(page.getByRole("contentinfo")).toHaveText(DISCLAIMER);
    await stillIsDrawn(page);
  }
  await page.goto("/privacy");
  await expect(page.getByRole("heading", { level: 1, name: "Privacy notice" })).toBeVisible();
  await expect(picture(page)).toHaveCount(0);
  expect(asked).not.toContain("brain-turn");
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`the form comes before the picture for the keyboard, and all fits at 1264 px, ${colorScheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width: 1264, height: 800 });
    await page.goto("/sign-in");
    await expect(pause(page)).toBeVisible();
    await page.keyboard.press("Tab");
    await expect(page.getByRole("link", { name: "NeuroScanAI" })).toBeFocused();
    await page.keyboard.press("Tab");
    await expect(page.getByLabel("Email")).toBeFocused();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1264);
    const [form, side] = [(await page.getByRole("main").boundingBox())!, (await picture(page).boundingBox())!];
    expect(side.x + side.width, "the picture is on the left").toBeLessThanOrEqual(form.x);
  });
}
