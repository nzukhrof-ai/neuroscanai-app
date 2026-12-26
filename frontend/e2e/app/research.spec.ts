import { madeUpEvaluations } from "../support/synthetic-evaluations";
import { expect, test } from "./fixtures";

// The Research page (D219, D220) with made-up figures.

test("a researcher opens it from the bottom of the sidebar", async ({ page, api }) => {
  api.signIn({ role: "researcher" });
  api.evaluations = madeUpEvaluations();
  await page.goto("/");
  const links = page.getByRole("navigation", { name: "Main" }).getByRole("link");
  await expect(links).toHaveText(["Dashboard", "New analysis", "History", "Settings", "Research"]); // no Report trail
  await links.last().click();
  await expect(page).toHaveURL(/\/research$/);
  await expect(page.getByRole("heading", { level: 1, name: "Research: model evaluations" })).toBeVisible();
  for (const { name } of api.evaluations.cards) {
    await expect(page.getByRole("table", { name: `Results: ${name}` }).locator("tbody tr")).toHaveCount(1);
  }
});

test("a clinician has no link, and the address says who it is for", async ({ page, api }) => {
  api.signIn();
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeVisible();
  await expect(page.getByRole("link", { name: /research/i })).toHaveCount(0);
  await page.goto("/research");
  await expect(page.getByText("This page is for researchers and administrators.")).toBeVisible();
  expect(api.count("GET /evaluations")).toBe(0);
});

test("at phone width the tables scroll inside their box, not the page", async ({ page, api }) => {
  api.signIn({ role: "researcher" });
  api.evaluations = madeUpEvaluations();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/research");
  await expect(page.getByRole("table", { name: "Results: Tumor type" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  for (const { name } of api.evaluations.cards) {
    const box = (await page.getByRole("region", { name, exact: true }).boundingBox())!;
    expect(box.x + box.width, name).toBeLessThanOrEqual(390 - 24); // the page keeps its margin
  }
});
