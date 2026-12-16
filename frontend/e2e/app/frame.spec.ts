import { SCAN_ID } from "../support/fake-api";
import { reportOf } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The frame around the pages (owner's design review of M6 commit 3), on the longest page there is.

const PAGE = `/analyses/${SCAN_ID}/report`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.report = reportOf();
});

test("the sidebar is as tall as a long page, and its links stay in view", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 600 });
  await page.goto(PAGE);
  await expect(page.getByRole("article", { name: "Report" })).toBeVisible();
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  expect(height, "the page must be longer than the window").toBeGreaterThan(700);
  expect((await page.locator("aside").boundingBox())!.height).toBe(height);

  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect(page.getByRole("contentinfo")).toBeInViewport();
  await expect(page.getByRole("complementary").getByRole("link", { name: "Dashboard" })).toBeInViewport();
});

test("the breadcrumb shows the trail on a desktop, and only the whole page name on a phone", async ({ page, api }) => {
  api.signIn({ email: "a.very.long.address.of.a.clinician@radiology.example.com" });
  await page.goto(PAGE);
  const crumbs = page.getByRole("navigation", { name: "Breadcrumb" });
  const parent = crumbs.getByRole("link", { name: "Analysis result" });
  await expect(parent).toBeVisible();

  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await expect(parent).toBeHidden();
    const current = crumbs.getByText("Report", { exact: true });
    await expect(current).toBeVisible();
    expect(await current.evaluate((e) => e.scrollWidth - e.clientWidth), "cut off").toBeLessThanOrEqual(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await expect(page.getByRole("button", { name: "Account menu" })).toBeInViewport({ ratio: 1 });
  }
});
