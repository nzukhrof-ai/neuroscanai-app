import { madeUpEvaluations } from "../support/synthetic-evaluations";
import { expect, test } from "./fixtures";

// The Benchmarks page (D128, D159). Made-up figures test the layout; "none yet" is what the page says
// without a results file.

const LABEL =
  "Offline evaluation on held-out test sets. The app runs the model files produced by that run; their SHA-256 is shown.";
const ROW_LABEL =
  "Offline evaluation on held-out test sets (15 Dec 2026, made-up notebook). The app runs the model files produced by that run; their SHA-256 is shown.";

test.beforeEach(({ api }) => {
  api.signIn();
});

test("no file yet: one line and a way on", async ({ page }) => {
  await page.goto("/benchmarks");
  await expect(page.getByText("No benchmark results yet.")).toBeVisible();
  await expect(page.getByRole("table")).toHaveCount(0);
});

test("every figure carries its label and date, with the limitations below", async ({ page, api }) => {
  api.evaluations = madeUpEvaluations();
  await page.goto("/benchmarks");
  const chosen = page.getByRole("table", { name: "Models chosen for the app" });
  const compared = page.getByRole("table", { name: "Compared, not chosen" });
  await expect(chosen).toBeVisible();
  const rows = api.evaluations.results.length;
  await expect(chosen.locator("tbody tr").or(compared.locator("tbody tr"))).toHaveCount(rows);
  await expect(page.getByText(LABEL, { exact: true })).toHaveCount(1);
  await expect(page.getByText(ROW_LABEL, { exact: true })).toHaveCount(rows);
  await expect(page.getByText("Model files (SHA-256)")).toHaveCount(rows);
  await expect(page.getByText("15 Dec 2026", { exact: true })).toHaveCount(rows);
  const limits = page.getByRole("region", { name: "Limitations" });
  for (const text of api.evaluations.limitations) await expect(limits.getByText(text)).toBeVisible();
});

test("at phone width the tables scroll inside their box, not the page", async ({ page, api }) => {
  api.evaluations = madeUpEvaluations();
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
