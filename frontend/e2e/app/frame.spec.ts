import type { Locator, Page } from "@playwright/test";

import { madeUpAccounts, madeUpHistory, madeUpLog, SCAN_ID } from "../support/fake-api";
import { madeUpEvaluations } from "../support/synthetic-evaluations";
import { greyPng, headPixels, pngMask, tumorPixels } from "../support/synthetic-images";
import { reportOf } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The frame around the pages (owner's design review of M6 commit 3), on the longest page there is.

const PAGE = `/analyses/${SCAN_ID}/report`;

test.beforeEach(({ api }) => {
  api.signIn();
  api.report = reportOf();
  // The report page loads them by itself, for the key image (D234).
  api.scanImage = greyPng(headPixels(128), 128, 128);
  api.scanMask = pngMask(tumorPixels(128), 128, 128);
});

const menu = (page: Page) => page.getByRole("banner").getByRole("navigation", { name: "Main" });
const keyImageLoaded = (page: Page) => expect(page.getByRole("img", { name: /^Key image/ })).toBeVisible();
const boxOf = async (locator: Locator) => (await locator.boundingBox())!;

test("the menu and the account stay in view on a long page, the disclaimer is at its end", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 600 });
  await page.goto(PAGE);
  await expect(page.getByRole("article", { name: "Report" })).toBeVisible();
  await keyImageLoaded(page);
  const height = await page.evaluate(() => document.documentElement.scrollHeight);
  expect(height, "the page must be longer than the window").toBeGreaterThan(700);

  await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
  await expect(page.getByRole("contentinfo")).toBeInViewport();
  await expect(page.getByRole("contentinfo")).toContainText("Decision support only. Not a diagnosis.");
  for (const link of await menu(page).getByRole("link").all()) await expect(link).toBeInViewport({ ratio: 1 });
  await expect(page.getByRole("button", { name: "Account menu" })).toBeInViewport({ ratio: 1 });
});

for (const role of ["clinician", "researcher", "admin"] as const) {
  test(`the menu is centred on one line for a ${role}, or behind the menu button`, async ({ page, api }) => {
    api.signIn({ role, email: "a.very.long.address.of.a.clinician@radiology.example.com" });
    await page.goto("/settings");
    for (const width of [1920, 1264, 1024]) {
      await page.setViewportSize({ width, height: 800 });
      await expect(menu(page)).toBeVisible();
      const boxes = await Promise.all((await menu(page).getByRole("link").all()).map(boxOf));
      expect(boxes.length).toBeGreaterThanOrEqual(5);
      expect(new Set(boxes.map(({ y }) => Math.round(y))).size, `one line at ${width}`).toBe(1);
      const group = await boxOf(menu(page));
      expect(Math.abs(group.x + group.width / 2 - width / 2), `centred at ${width}`).toBeLessThanOrEqual(1);
      const logo = await boxOf(page.getByRole("link", { name: "NeuroScanAI" }));
      const account = await boxOf(page.getByRole("button", { name: "Account menu" }));
      expect(logo.x + logo.width, `logo at ${width}`).toBeLessThanOrEqual(group.x);
      expect(group.x + group.width, `account at ${width}`).toBeLessThanOrEqual(account.x);
      expect(account.x + account.width).toBeLessThanOrEqual(width);
      await expect(page.getByRole("button", { name: "Open navigation" })).toBeHidden();
    }
    for (const width of [1023, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await expect(menu(page)).toBeHidden();
      await expect(page.getByRole("button", { name: "Open navigation" })).toBeInViewport({ ratio: 1 });
      await expect(page.getByRole("button", { name: "Account menu" })).toBeInViewport({ ratio: 1 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    }
  });
}

test("the menu works by keyboard, in the bar and in the panel on a phone", async ({ page }) => {
  await page.goto("/settings");
  await menu(page).getByRole("link", { name: "Dashboard" }).focus();
  for (const name of ["New analysis", "History"]) {
    await page.keyboard.press("Tab");
    await expect(menu(page).getByRole("link", { name })).toBeFocused();
  }
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/history$/);

  await page.setViewportSize({ width: 390, height: 844 });
  const button = page.getByRole("button", { name: "Open navigation" });
  const panel = page.getByRole("dialog", { name: "Navigation" });
  await button.focus();
  await page.keyboard.press("Enter");
  await expect(panel).toBeInViewport({ ratio: 1 });
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(button).toBeFocused();

  await page.keyboard.press("Enter");
  await expect(panel.getByRole("button", { name: "Close navigation" })).toBeFocused();
  for (const name of ["Dashboard", "New analysis", "History", "Report trail", "Settings"]) {
    await page.keyboard.press("Tab");
    await expect(panel.getByRole("link", { name })).toBeFocused();
  }
  await page.keyboard.press("Tab"); // stays inside the panel
  await expect(panel.getByRole("button", { name: "Close navigation" })).toBeFocused();
  await page.keyboard.press("Shift+Tab");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/settings$/);
  await expect(panel).toBeHidden();
});

test("the sticky bars never cover what has the focus, and the bar's own links do not move the page", async ({ page, api }) => {
  api.history = madeUpHistory(30);
  // [covered by, what] for the focused element: anything but itself, its content or its label.
  const covered = () =>
    page.evaluate(() => {
      const element = document.activeElement!;
      if (element === document.body || element.closest("header, [data-bottom-bar], a[href='#main']")) return null;
      const { left, top, width, height } = element.getBoundingClientRect();
      if (height > 300) return null; // the whole page (main), not a field
      const hit = (y: number) => document.elementFromPoint(left + width / 2, y)?.closest("header, [data-bottom-bar], thead");
      const under = hit(top + 2) ?? hit(top + height - 2);
      const bar = document.querySelector("header")!.getBoundingClientRect().bottom;
      const name = element.getAttribute("aria-label") ?? element.id ?? element.textContent;
      return under && !under.contains(element) || top < bar ? `${name} at ${Math.round(top)}` : null;
    });
  for (const [address, ready, height] of [
    ["/history", page.getByRole("table"), 500],
    ["/analyses/new", page.getByLabel("Patient name"), 500],
    [PAGE, page.getByRole("article", { name: "Report" }), 500],
  ] as const) {
    await page.setViewportSize({ width: 1440, height });
    await page.goto(address);
    await expect(ready).toBeVisible();
    if (address === PAGE) await keyImageLoaded(page);
    for (const key of ["Tab", "Shift+Tab"]) {
      for (let step = 0; step < 28; step++) {
        await page.keyboard.press(key);
        expect(await covered(), `${address} ${key} ${step}`).toBeNull();
      }
    }
  }

  // The bar at the bottom of "New analysis" has a button only with a file.
  await page.goto("/analyses/new");
  await page.getByLabel("Scan file").setInputFiles({ name: "scan.png", mimeType: "image/png", buffer: greyPng(headPixels(64), 64, 64) });
  await expect(page.getByRole("button", { name: "Analyse scan" })).toBeEnabled();
  await page.evaluate(() => window.scrollTo(0, 40));
  await page.getByRole("button", { name: "Analyse scan" }).focus();
  expect(await page.evaluate(() => window.scrollY)).toBe(40);

  await page.goto(PAGE);
  await expect(page.getByRole("article", { name: "Report" })).toBeVisible();
  await keyImageLoaded(page);
  await page.evaluate(() => window.scrollTo(0, 300));
  await menu(page).getByRole("link", { name: "History" }).focus();
  expect(await page.evaluate(() => window.scrollY)).toBe(300);
  await page.getByRole("link", { name: "Skip to content" }).focus();
  await page.keyboard.press("Enter");
  const title = await boxOf(page.getByRole("heading", { level: 1 }));
  expect(title.y, "the title is below the bar").toBeGreaterThanOrEqual(72);
});

// Firefox does not scroll to what is partly in view already, so each control is put partly under the bar first (D237).
test("a control partly under the top bar comes out from under it when it gets the focus, on every page", async ({ page, api }) => {
  api.history = madeUpHistory(30);
  await page.setViewportSize({ width: 1440, height: 500 });
  for (const address of ["/", "/history", "/analyses/new", `/analyses/${SCAN_ID}`, PAGE, "/settings"]) {
    await page.goto(address);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const { tried, hidden } = await page.evaluate(async () => {
      const frame = () => new Promise((done) => requestAnimationFrame(done));
      const bar = document.querySelector("[data-top-bar]")!.getBoundingClientRect().bottom;
      const controls = [...document.querySelectorAll<HTMLElement>("main :is(a[href], button, input, select, textarea)")];
      const found = { tried: 0, hidden: [] as string[] };
      for (const control of controls) {
        const { top, height } = control.getBoundingClientRect();
        if (height < 12 || height > 200) continue; // hidden for the eye, or a whole area
        window.scrollTo(0, window.scrollY + top - bar + height / 2);
        await frame();
        // Only what really is half under the bar now: near the end of a page it cannot get there.
        if (control.getBoundingClientRect().top >= bar || (control as HTMLButtonElement).disabled) continue;
        found.tried += 1;
        (document.activeElement as HTMLElement).blur();
        control.focus();
        await frame();
        const now = control.getBoundingClientRect().top;
        if (document.activeElement === control && now < bar) {
          found.hidden.push(`${control.getAttribute("aria-label") ?? control.textContent} at ${Math.round(now)}`);
        }
      }
      return found;
    });
    expect(hidden, address).toEqual([]);
    if (address === "/history" || address === "/settings") expect(tried, address).toBeGreaterThan(3);
  }
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`every table fits at 1264 px without a scroll bar, ${colorScheme}`, async ({ page, api }) => {
    api.signIn({ email: "admin@example.com", role: "admin", two_factor_enabled: true });
    api.history = madeUpHistory(30);
    api.accounts = madeUpAccounts();
    api.log = madeUpLog(api.accounts);
    api.evaluations = madeUpEvaluations();
    await page.emulateMedia({ colorScheme });
    await page.setViewportSize({ width: 1264, height: 900 });
    for (const address of ["/", "/history", "/admin", "/admin/audit", "/research"]) {
      await page.goto(address);
      await expect(page.getByRole("table").first()).toBeVisible();
      const tooWide = await page.getByRole("table").evaluateAll((tables) =>
        tables.flatMap((table) => {
          const box = table.parentElement!;
          return box.scrollWidth > box.clientWidth ? [`${table.getAttribute("aria-label")}: ${box.scrollWidth} in ${box.clientWidth}`] : [];
        }),
      );
      expect(tooWide, address).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth), address).toBeLessThanOrEqual(1264);
    }
  });
}

test("the breadcrumb shows the trail on a desktop, and only the whole page name on a phone", async ({ page, api }) => {
  api.signIn({ email: "a.very.long.address.of.a.clinician@radiology.example.com" });
  await page.goto(PAGE);
  const crumbs = page.getByRole("navigation", { name: "Breadcrumb" });
  const parent = crumbs.getByRole("link", { name: "Analysis result" });
  await expect(parent).toBeVisible();
  await keyImageLoaded(page);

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
