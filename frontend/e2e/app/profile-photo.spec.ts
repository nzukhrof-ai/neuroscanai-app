import { greyPng } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// The profile photo (D248): a made-up grey picture.
const PICTURE = greyPng(new Uint8Array(64 * 64).fill(140), 64, 64);

test("a photo added on the dashboard is shown there and in Settings, until it is removed", async ({ page, api }) => {
  api.signIn();
  await page.goto("/");
  await page.getByRole("button", { name: "Add a profile photo" }).click();
  const dialog = page.getByRole("dialog", { name: "Profile photo" });
  await dialog.getByLabel("Profile photo file").setInputFiles({ name: "me.png", mimeType: "image/png", buffer: PICTURE });
  await expect(dialog.getByText("Photo saved.")).toBeVisible();
  await dialog.getByRole("button", { name: "Done" }).click();
  const shown = page.getByRole("button", { name: "Change your profile photo" }).locator("img");
  await expect(shown).toBeVisible(); // also: the page's security policy lets it show
  expect(await shown.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(64);

  await page.goto("/settings");
  const card = page.locator("section", { has: page.getByRole("heading", { level: 2, name: "Your profile" }) });
  await expect(card.locator("[data-photo=own] img")).toBeVisible();
  await card.getByRole("button", { name: "Remove photo" }).click();
  await expect(card.getByText("Photo removed.")).toBeVisible();
  await expect(card.locator("[data-photo=none]")).toBeVisible();
  expect(api.count("DELETE /auth/me/photo")).toBe(1);
});

test("the photo choice fits a phone", async ({ page, api }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  api.signIn();
  await page.goto("/settings");
  await expect(page.getByRole("button", { name: "Add photo" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
