import { madeUpHistory, SCAN_ID } from "../support/fake-api";
import { expect, test } from "./fixtures";

test.beforeEach(({ api }) => {
  api.signIn();
  api.history = madeUpHistory(30);
  api.use3dScan({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] });
});

test("from a dashboard count to the filtered history, a result, and back", async ({ page, api }) => {
  api.history[1]!.id = SCAN_ID; // the uncertain one, whose result page the fake can show
  await page.goto("/");
  await expect(page.getByRole("table", { name: "Recent analyses" }).getByRole("row")).toHaveCount(6);
  await page.getByRole("link", { name: /^Uncertain results/ }).click();
  await expect(page).toHaveURL(/\/history\?uncertain=true$/);
  const rows = page.getByRole("table", { name: "Your analyses" }).getByRole("row");
  const uncertain = api.history.filter((scan) => scan.result?.uncertain).length;
  await expect(rows).toHaveCount(uncertain + 1);

  await rows.nth(1).getByRole("link").first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible();
  const crumbs = page.getByRole("navigation", { name: "Breadcrumb" });
  await expect(crumbs.getByRole("link", { name: "History" })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/\/history\?uncertain=true$/);
  await expect(page.getByLabel("Uncertain only")).toBeChecked();
});

test("filters, the next page, and deleting a row", async ({ page, api }) => {
  await page.goto("/history");
  await expect(page.getByText("Showing 25 of 30")).toBeVisible();
  await page.getByRole("button", { name: "Show more" }).click();
  await expect(page.getByText("Showing 30 of 30")).toBeVisible();

  await page.getByLabel("Status").selectOption("rejected");
  await expect(page).toHaveURL(/status=rejected/);
  const left = api.history.filter((scan) => scan.status === "rejected");
  await expect(page.getByText(`Showing ${left.length} of ${left.length}`)).toBeVisible();

  await page.getByRole("button", { name: /^Delete the scan of/ }).first().click();
  const dialog = page.getByRole("dialog", { name: "Delete this scan?" });
  await dialog.getByRole("button", { name: "Delete scan" }).click();
  await expect(page.getByText(`Scan deleted. Showing ${left.length - 1} of ${left.length - 1}`)).toBeVisible();
  expect(api.count(`DELETE /scans/${left[0]!.id}`)).toBe(1);
});

test("a scan deleted on its own page leads to the history", async ({ page, api }) => {
  await page.goto(`/analyses/${SCAN_ID}`);
  await page.getByRole("button", { name: "Delete scan" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete scan" }).click();
  await expect(page).toHaveURL(/\/history$/);
  expect(api.count(`DELETE /scans/${SCAN_ID}`)).toBe(1);
});

test("phone width: the table scrolls inside its box, the page does not", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/history");
  await expect(page.getByRole("table")).toBeVisible();
  const tooWide = () => document.documentElement.scrollWidth - document.documentElement.clientWidth;
  expect(await page.evaluate(tooWide)).toBe(0);
  await page.goto("/");
  await expect(page.getByRole("table")).toBeVisible();
  expect(await page.evaluate(tooWide)).toBe(0);
});

test("name and ID are on the owner's dashboard, the history has the ID only (D208, D231)", async ({ page, api }) => {
  await page.goto("/history");
  await expect(page.getByRole("columnheader", { name: "Patient ID" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "TEST-0030" })).toBeVisible();
  await expect(page.getByText("Test Patient")).toHaveCount(0);
  expect(api.queries[api.calls.indexOf("GET /scans")]).toContain("patient_ids=true");
  const before = api.calls.length;
  await page.goto("/");
  await expect(page.getByRole("rowheader", { name: "Test Patient 0030 TEST-0030" })).toBeVisible();
  // One request for all of it, because each is an audit entry.
  expect(api.calls.slice(before).filter((call) => call === "GET /scans/dashboard")).toHaveLength(1);
  expect(api.calls.slice(before)).not.toContain("GET /scans");
});
