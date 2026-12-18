import { expect, test } from "./fixtures";

// The Benchmarks page with the committed results file, as GET /evaluations gives it (D128).

const LABEL = "Offline evaluation on Kaggle, not the model running in this app";

test.beforeEach(({ api }) => {
  api.signIn();
});

test("every figure carries its label and date, with the limitations below", async ({ page, api }) => {
  await page.goto("/benchmarks");
  const chosen = page.getByRole("table", { name: "Models chosen for the app" });
  const compared = page.getByRole("table", { name: "Compared, not chosen" });
  await expect(chosen).toBeVisible();
  const rows = api.evaluations.results.length;
  await expect(chosen.locator("tbody tr").or(compared.locator("tbody tr"))).toHaveCount(rows);
  await expect(page.getByText(LABEL)).toHaveCount(rows + 1);
  await expect(page.getByText("15 Dec 2026", { exact: true })).toHaveCount(rows);
  const limits = page.getByRole("region", { name: "Limitations" });
  for (const text of api.evaluations.limitations) await expect(limits.getByText(text)).toBeVisible();
});

test("at phone width the tables scroll inside their box, not the page", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/benchmarks");
  await expect(page.getByRole("table", { name: "Models chosen for the app" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  // Not only no scrolling: no box may be cut off at the right edge either.
  for (const name of ["Models chosen for the app", "Compared, not chosen"]) {
    const box = (await page.getByRole("region", { name }).boundingBox())!;
    expect(box.x + box.width, name).toBeLessThanOrEqual(390 - 24); // the page keeps its margin
  }
});

test("no file yet: one line and a way on", async ({ page, api }) => {
  api.evaluations = { ...api.evaluations, available: false, title: null, recorded_on: null, results: [], limitations: [] };
  await page.goto("/benchmarks");
  await expect(page.getByText("No benchmark results yet.")).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
});
