import { madeUpHistory, SCAN_ID } from "../support/fake-api";
import { expect, test } from "./fixtures";

// The Report trail page (D218): live steps, the report asked for here, then the whole trail.

test("follows a running analysis to the finished trail", async ({ page, api }) => {
  api.signIn().use3dStudy({ dims: [40, 48, 30], spacing: [4, 4, 5] });
  const [running, ...older] = madeUpHistory(4);
  api.history = [{ ...running!, id: SCAN_ID }, ...older];
  Object.assign(api.scan, { status: "processing", step: "segmenting" });
  await page.goto("/");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Report trail" }).click();
  const steps = page.getByRole("list", { name: "Steps" }).getByRole("listitem");
  await expect(steps).toHaveText([/MRI check\s*Done/, /Outline\s*Running/, /Waiting/, /Waiting/, /Waiting/, /Waiting/]);

  api.scan.step = "measuring";
  await expect(steps.nth(3)).toHaveText(/Facts\s*Running/);
  Object.assign(api.scan, { status: "done", step: null });
  await page.getByRole("button", { name: "Write report" }).click();
  await expect(steps.nth(4)).toHaveText(/Writing report\s*Running/);

  const trail = page.getByRole("region", { name: "Report trail" });
  await expect(trail.getByRole("heading", { level: 2 })).toHaveCount(6);
  await expect(page.getByRole("list", { name: "Steps" })).toHaveCount(0);
  // Steps are named by what they do: no model name anywhere on the page.
  await expect(page.locator("main")).not.toContainText(/nnunet|llama|convnext|densenet|cgvm|mock/i);
});

test("nothing analysed yet: one line and one button", async ({ page, api }) => {
  api.signIn();
  await page.goto("/report-trail");
  await expect(page.getByText("No reports yet")).toBeVisible();
  await page.getByRole("link", { name: "Start a new analysis" }).click();
  await expect(page).toHaveURL(/\/analyses\/new$/);
});

test("fits a phone", async ({ page, api }) => {
  api.signIn();
  api.history = [{ ...madeUpHistory(2)[1]!, id: SCAN_ID, report: null }];
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/report-trail");
  await expect(page.getByRole("button", { name: "Write report" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
