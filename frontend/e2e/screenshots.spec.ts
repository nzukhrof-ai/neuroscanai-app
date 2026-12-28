import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import path from "node:path";

import { FakeApi, madeUpAccounts, madeUpHistory, madeUpLog, SCAN_ID } from "./support/fake-api";
import { NO_EVALUATIONS } from "./support/synthetic-evaluations";
import { writeCaseFolder } from "./support/synthetic-dicom";
import { olderReport, report2d, reportOf, TEST_DETAILS } from "./support/synthetic-report";
import { greyPng, headPixels, pngMask, tumorPixels } from "./support/synthetic-images";

// Screenshots for the owner's design reviews (docs/progress.md, M4): the dashboard and one
// placeholder page (commit 3), sign-in and sign-up (commit 4); light and dark, desktop width.
// Run with the app up through Caddy:  npm run screenshots
//
// For the signed-in pages only GET /auth/me (a synthetic clinician) is answered here, so no real
// account is needed; the pages themselves, their CSP and headers come from the real server.

const OUT = path.resolve(__dirname, "..", "..", "docs", "screenshots");

const USER = {
  id: "00000000-0000-4000-8000-000000000001",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};

/**
 * Console errors on the page (CSP refusals show up here). Signed out, the browser also logs the
 * API's expected 401 answers ("not signed in") as errors; only those are left out.
 */
function watchErrors(page: Page, { expect401 = false } = {}) {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    if (expect401 && /status of 401/.test(message.text())) return;
    errors.push(message.text());
  });
  page.on("pageerror", (error) => errors.push(error.message));
  return errors;
}

async function chooseTheme(page: Page, theme: "light" | "dark") {
  // Without HTTPS (a production server on 127.0.0.1, E2E_BASE_URL) the Secure cookie cannot be set
  // from here; the page then follows the system's choice, which has the same colours (D77).
  if (test.info().project.use.baseURL!.startsWith("http:")) {
    await page.emulateMedia({ colorScheme: theme });
    return;
  }
  await page.context().addCookies([
    {
      name: "__Host-ns_theme",
      value: theme,
      url: test.info().project.use.baseURL!,
      secure: true,
      sameSite: "Strict",
    },
  ]);
}

async function signedIn(page: Page, theme: "light" | "dark") {
  const errors = watchErrors(page);
  await chooseTheme(page, theme);
  await page.route("**/auth/me", (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(USER) }),
  );
  return errors;
}

async function settle(page: Page) {
  await page.evaluate(() => document.fonts.ready);
  await expect(page.getByRole("button", { name: "Account menu" })).toBeVisible();
}

// The dashboard and the history with a made-up list (M7 commit 1).
for (const theme of ["light", "dark"] as const) {
  for (const [name, address] of [["dashboard", "/"], ["history", "/history"]] as const) {
    test(`${name}, ${theme}`, async ({ page }) => {
      const errors = watchErrors(page);
      await chooseTheme(page, theme);
      const api = new FakeApi().signIn();
      api.history = madeUpHistory(name === "history" ? 12 : 30);
      await api.install(page.context());
      await page.goto(address);
      await settle(page);
      await expect(page.getByRole("table")).toBeVisible();
      await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`) });
      if (name === "history") {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.screenshot({ path: path.join(OUT, `history-phone-${theme}.png`) });
      }
      expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
    });
  }

  // The admin pages (M7 commit 4), with made-up accounts and entries.
  for (const [name, address] of [["admin-accounts", "/admin"], ["admin-audit", "/admin/audit"]] as const) {
    test(`${name}, ${theme}`, async ({ page }) => {
      const errors = watchErrors(page);
      await chooseTheme(page, theme);
      const api = new FakeApi().signIn({ email: "admin@example.com", role: "admin", two_factor_enabled: true });
      api.accounts = madeUpAccounts();
      api.log = madeUpLog(api.accounts);
      await api.install(page.context());
      await page.goto(address);
      await settle(page);
      await expect(page.getByRole("table")).toBeVisible();
      if (name === "admin-audit") {
        await page.getByRole("button", { name: "Verify log" }).click();
        await expect(page.getByText(/The chain is intact/)).toBeVisible();
        await page.mouse.click(5, 895); // no focus ring in the picture
      }
      await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`) });
      if (name === "admin-accounts") {
        await page.getByRole("button", { name: "Reset two-factor for s.ahmed@example.com" }).click();
        await page.screenshot({ path: path.join(OUT, `admin-reset-${theme}.png`) });
      } else if (theme === "light") {
        await page.setViewportSize({ width: 390, height: 844 });
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
        await page.screenshot({ path: path.join(OUT, "admin-audit-phone-light.png") });
      }
      expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
    });
  }

  test(`your data, ${theme}`, async ({ page }) => {
    const errors = await signedIn(page, theme);
    await page.goto("/settings/data");
    await settle(page);
    await expect(page.getByRole("button", { name: "Download my data" })).toBeVisible();
    await page.screenshot({ path: path.join(OUT, `your-data-${theme}.png`) });
    await page.getByRole("button", { name: "Delete my account" }).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await page.screenshot({ path: path.join(OUT, `delete-account-${theme}.png`) });
    expect(errors).toEqual([]);
  });
}

// The Research page with the committed results file (D220), as a researcher sees it.
test("research, light", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn({ email: "researcher@example.com", role: "researcher" });
  const file = JSON.parse(readFileSync(path.resolve(OUT, "..", "benchmarks", "current_models.json"), "utf-8"));
  const plain = { count: null, total: null };
  api.evaluations = {
    ...NO_EVALUATIONS,
    ...file,
    available: true,
    cards: file.cards.map((card: object) => ({ temperature: null, ...card })),
    results: file.results.map((result: { metrics: Record<string, object> }) => ({
      n_per_class: null,
      in_app: true,
      ...result,
      metrics: Object.fromEntries(Object.entries(result.metrics).map(([name, metric]) => [name, { ...plain, ...metric }])),
    })),
  };
  await api.install(page.context());
  await page.goto("/research");
  await settle(page);
  await expect(page.getByRole("table")).toHaveCount(file.cards.length);
  await page.screenshot({ path: path.join(OUT, "research-light.png"), fullPage: true });
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});

// The Report trail page (D218): an analysis that is running, and a finished report. Made-up data.
test("report trail page, light", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn().use3dStudy({ dims: [240, 240, 155], spacing: [1, 1, 1] });
  const row = { ...madeUpHistory(2)[1]!, id: SCAN_ID, input_type: "3d_volume" as const, upload_format: "nifti_gz" as const };
  api.history = [{ ...row, status: "processing", result: null, report: null }, ...madeUpHistory(6).slice(1)];
  Object.assign(api.scan, { status: "processing", step: "classifying" });
  await api.install(page.context());
  await page.goto("/report-trail");
  await settle(page);
  await expect(page.getByRole("list", { name: "Steps" })).toContainText("Running");
  await page.screenshot({ path: path.join(OUT, "report-trail-page-running-light.png") });

  Object.assign(api.scan, { status: "done", step: null });
  api.report = reportOf();
  api.history = [{ ...row, report: "done" }, ...madeUpHistory(6).slice(1)];
  await page.goto("/report-trail");
  await settle(page);
  await page.getByRole("button", { name: /^5\. Location/ }).click();
  await page.mouse.click(5, 895); // no focus ring in the picture
  await page.screenshot({ path: path.join(OUT, "report-trail-page-light.png"), fullPage: true });
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});

// Sign-in pages (M4 commit 4): signed out for real, every call goes to the real API.
for (const theme of ["light", "dark"] as const) {
  test(`sign in, ${theme}`, async ({ page }) => {
    const errors = watchErrors(page, { expect401: true });
    await chooseTheme(page, theme);
    await page.goto("/sign-in");
    await page.evaluate(() => document.fonts.ready);
    await expect(page.getByRole("heading", { level: 1, name: "Sign in" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Sign in with Google" })).toBeVisible();
    // caret "initial": hiding it changes the fields' style, which React reports if it is still starting.
    await page.screenshot({ path: path.join(OUT, `sign-in-${theme}.png`), caret: "initial" });
    expect(errors, "no console errors apart from expected 401s").toEqual([]);
  });

  test(`sign up, ${theme}`, async ({ page }) => {
    const errors = watchErrors(page, { expect401: true });
    await chooseTheme(page, theme);
    await page.goto("/sign-up");
    await page.evaluate(() => document.fonts.ready);
    await expect(page.getByRole("heading", { level: 1, name: "Create an account" })).toBeVisible();
    // Typed in, so the strength meter shows (its library loads on demand, under the CSP).
    await page.getByLabel("Email").fill("clinician@example.com");
    await page.getByLabel("Password", { exact: true }).fill("glacier-violin-tundra-41");
    await expect(page.getByText(/^(Good|Strong) password\.$/)).toBeVisible();
    await page.mouse.click(5, 5); // move focus away, so no focus ring in the picture
    await page.screenshot({ path: path.join(OUT, `sign-up-${theme}.png`), fullPage: true });
    expect(errors, "no console errors apart from expected 401s").toEqual([]);
  });
}

// Security settings (M4 commit 5): the two-factor setup step with the QR code. The setup call is
// answered here with a synthetic secret; the QR code is drawn by the page itself.
const SYNTHETIC_SECRET = "SYNTHETIC".padEnd(32, "A");
for (const theme of ["light", "dark"] as const) {
  test(`security settings, two-factor setup with QR code, ${theme}`, async ({ page }) => {
    const errors = await signedIn(page, theme);
    await page.route("**/auth/csrf", (route) => route.fulfill({ json: { csrf_token: "synthetic" } }));
    await page.route("**/auth/2fa/setup", (route) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          otpauth_uri: `otpauth://totp/NeuroScanAI:clinician%40example.com?secret=${SYNTHETIC_SECRET}&issuer=NeuroScanAI`,
          secret: SYNTHETIC_SECRET,
        }),
      }),
    );
    await page.goto("/settings/security");
    await settle(page);
    await page.getByRole("button", { name: "Turn on" }).click();
    await page.getByLabel("Current password").fill("glacier-violin-tundra-41");
    await page.getByRole("button", { name: "Continue" }).click();
    await expect(page.getByRole("img", { name: "QR code for your authenticator app" })).toBeVisible();
    await page.mouse.click(5, 895); // move focus away, so no focus ring in the picture
    await page.screenshot({ path: path.join(OUT, `security-2fa-setup-${theme}.png`), fullPage: true });
    expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
  });
}

test("account menu open, light", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  await new FakeApi().signIn().install(page.context());
  await page.goto("/");
  await settle(page);
  await page.getByRole("button", { name: "Account menu" }).click();
  await expect(page.getByRole("menu")).toBeVisible();
  await page.screenshot({ path: path.join(OUT, "account-menu-light.png") });

  // The confirmation dialog uses the same scroll lock; open it, then cancel (nothing is sent).
  await page.getByRole("menuitem", { name: "Sign out of all devices" }).click();
  const dialog = page.getByRole("dialog", { name: "Sign out of all devices?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});

// Results page (M5 commit 3): a drawn head and a synthetic result, answered by the fake API of the
// browser suite. Full page, because the facts can be taller than the window.
for (const theme of ["light", "dark"] as const) {
  const pictures: Record<string, (api: FakeApi) => void> = {
    "analysis-result": () => undefined,
    "analysis-result-uncertain": ({ scan }) => {
      scan.facts.tumor_type = { label: "meningioma", confidence: 0.61, uncertain: true };
      scan.uncertain = "Uncertain \u2014 specialist review recommended";
    },
    "analysis-result-3d": (api) => {
      api.scan.burned_in_text_warning = null;
      api.use3dScan({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
    },
    "analysis-result-3d-study": (api) => {
      api.report = reportOf(); // "Open report", as after a new analysis (D229)
      api.scan.burned_in_text_warning = null;
      api.use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
    },
    "analysis-result-3d-study-t2": (api) => {
      api.scan.burned_in_text_warning = null;
      api.use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
    },
    // Uncertain, off the atlas grid (no side), and files that do not record the patient.
    "analysis-result-3d-study-uncertain": (api) => {
      api.scan.burned_in_text_warning = null;
      const { scan } = api.use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
      scan.uncertain = "Uncertain \u2014 specialist review recommended";
      Object.assign(scan.facts, {
        tumor_type: { label: "glioma", confidence: 0.62, uncertain: true },
        hemisphere: "cannot_verify",
        regions: [],
      });
      Object.assign(scan.analyzer, {
        classes: [
          { label: "glioma", probability: 0.62 },
          { label: "meningioma", probability: 0.301 },
          { label: "pituitary", probability: 0.079 },
        ],
        location_note:
          "Side and regions cannot be verified for this scan, because it is not aligned to the brain atlas the location check uses.",
      });
      scan.study!.match_warning =
        "These files do not record the patient or the study, so it could not be checked that the T1C and the T2 belong to the same examination.";
    },
    "analysis-result-3d-study-no-t2": (api) => {
      api.scan.burned_in_text_warning = null;
      api.use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] }).useNoT2();
    },
    "analysis-waiting-3d-study": ({ scan }) => {
      scan.status = "processing";
      scan.progress = "Segmenting: outlining the tumor";
      scan.study = { sequences: ["t1c", "t2"], waiting_for: [], wait_minutes: 30, match_warning: null, t2_warning: null };
      scan.created_at = new Date(Date.now() - 134_000).toISOString();
    },
    "analysis-result-3d-no-orientation": (api) => {
      api.scan.burned_in_text_warning = null;
      api.use3dScan({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] }).useNoOrientation();
    },
    "analysis-result-3d-no-tumor": (api) => {
      api.scan.burned_in_text_warning = null;
      api.use3dScan({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] }).useNoTumor();
    },
    "analysis-rejected": ({ scan }) => {
      Object.assign(scan, { status: "rejected", error: "We could not confirm this is a brain MRI. Check the file, or try another series from the same examination." });
      Object.assign(scan, { facts: null });
    },
    "analysis-waiting": ({ scan }) => {
      scan.status = "processing";
      scan.created_at = new Date(Date.now() - 8000).toISOString();
    },
  };
  for (const [name, change] of Object.entries(pictures)) {
    test(`results page: ${name}, ${theme}`, async ({ page }) => {
      const errors = watchErrors(page);
      await chooseTheme(page, theme);
      const size = 512;
      const api = new FakeApi().signIn();
      api.scan.burned_in_text_warning =
        "Images of this type often have names or dates burned into the pixels. Check the image before sharing it.";
      api.scanImage = greyPng(headPixels(size), size, size);
      api.scanMask = pngMask(tumorPixels(size), size, size);
      change(api);
      await api.install(page.context());
      await page.goto(`/analyses/${SCAN_ID}`);
      await settle(page);
      if (api.scan.status === "rejected") await expect(page.getByText("Scan not accepted").last()).toBeVisible();
      else if (api.scan.status === "processing") await expect(page.getByRole("timer")).toBeVisible();
      else await expect(page.getByTestId(api.scanMask ? "mask-layer" : "image-layer")).toBeVisible();
      if (name === "analysis-result-3d-study-t2") {
        await page.getByRole("button", { name: "T2", exact: true }).click();
        await expect(page.getByRole("img", { name: /^T2, / })).toBeVisible();
        await page.mouse.click(5, 895); // no focus ring in the picture
      }
      await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`), fullPage: true });
      if (name === "analysis-result-3d-study") {
        await page.setViewportSize({ width: 390, height: 844 });
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
        await page.screenshot({ path: path.join(OUT, `analysis-result-3d-study-phone-${theme}.png`), fullPage: true });
      }
      expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
    });
  }
}

// The steps of an analysis that was started from New analysis (D229), and the page on a phone.
for (const theme of ["light", "dark"] as const) {
  test(`analysis with its report, ${theme}`, async ({ page }) => {
    const errors = watchErrors(page);
    await chooseTheme(page, theme);
    const api = new FakeApi().signIn().use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
    api.scan.created_at = new Date(Date.now() - 412_000).toISOString();
    api.report = reportOf({ status: "processing", step: "writing", report: null, checks: null });
    api.reportToCome = api.report; // keeps being written
    await api.install(page.context());
    await page.addInitScript((id) => sessionStorage.setItem(`ns_report_after:${id}`, "1"), SCAN_ID);
    await page.goto(`/analyses/${SCAN_ID}`);
    await settle(page);
    await expect(page.getByText("Analysis finished. Writing the report")).toBeVisible();
    await page.screenshot({ path: path.join(OUT, `analysis-report-running-${theme}.png`), animations: "disabled" });
    if (theme === "light") {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.goto("/analyses/new");
      await page.getByLabel("Scan file").setInputFiles({ name: "head.png", mimeType: "image/png", buffer: greyPng(headPixels(256), 256, 256) });
      await expect(page.getByTestId("chosen")).toContainText("head.png");
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
      await page.screenshot({ path: path.join(OUT, "new-analysis-phone-light.png") });
    }
    expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
  });
}

// The 3D view (D217) with the drawn head's model.
test("3D view, light", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn().use3dStudy({ dims: [200, 240, 130], spacing: [0.9, 0.9, 1.4] });
  api.scan.burned_in_text_warning = null;
  await api.install(page.context());
  await page.goto(`/analyses/${SCAN_ID}`);
  await settle(page);
  await page.getByRole("tab", { name: "3D view" }).click();
  await expect(page.getByTestId("direction-L")).toBeVisible();
  await page.mouse.click(5, 895); // no focus ring in the picture
  await page.screenshot({ path: path.join(OUT, "3d-view-light.png"), fullPage: true });
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});

// Report page (M6 commit 3): made-up reports. The first has every sentence status.
for (const theme of ["light", "dark"] as const) {
  const reports = {
    report: reportOf(),
    "report-2d": report2d(),
    "report-older": olderReport(),
    "report-waiting": reportOf({ status: "processing", report: null, checks: null }),
  };
  for (const [name, report] of Object.entries(reports)) {
    test(`report page: ${name}, ${theme}`, async ({ page }) => {
      const errors = watchErrors(page);
      await chooseTheme(page, theme);
      const api = new FakeApi().signIn();
      api.report = report;
      api.scanImage = greyPng(headPixels(256), 256, 256); // the key image beside the report (D234)
      api.scanMask = pngMask(tumorPixels(256), 256, 256);
      if (name === "report") api.patient = TEST_DETAILS; // the others show "Not provided"
      api.reportToCome = report; // a waiting report keeps waiting
      await api.install(page.context());
      await page.goto(`/analyses/${SCAN_ID}/report`);
      await settle(page);
      const done = report.status === "done";
      const waiting = page.getByRole("heading", { name: "Report in progress" });
      await expect(done ? page.getByRole("article", { name: "Report" }) : waiting).toBeVisible();
      await page.screenshot({ path: path.join(OUT, `${name}-${theme}.png`), fullPage: true });
      if (name === "report") {
        await page.setViewportSize({ width: 390, height: 844 });
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
        await page.screenshot({ path: path.join(OUT, `report-phone-${theme}.png`), fullPage: true });
      }
      expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
    });
  }
}

// Approving without the patient's name and ID (D224).
test("approval refused without patient details", async ({ page }) => {
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn();
  api.report = reportOf();
  await api.install(page.context());
  await page.goto(`/analyses/${SCAN_ID}/report`);
  await settle(page);
  await page.getByRole("button", { name: "Approve report" }).click();
  await expect(page.getByRole("dialog").getByRole("alert")).toBeVisible();
  await page.screenshot({ path: path.join(OUT, "report-approval-refused-light.png") });
});

// An upload with several series: the user picks the T1C and the T2 (D227). Made-up data.
test("series picker", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn().useSeries(greyPng(headPixels(160), 160, 160));
  await api.install(page.context());
  await page.goto(`/analyses/${SCAN_ID}`);
  await settle(page);
  await page.getByRole("button", { name: "Use AX T1 POST GAD as T1C" }).click();
  await page.getByRole("button", { name: "Use AX T2 FSE as T2" }).click();
  await expect(page.getByRole("img", { name: /^Middle slice/ })).toHaveCount(5);
  await page.screenshot({ path: path.join(OUT, "series-picker-light.png"), fullPage: true, animations: "disabled" });
  expect(errors).toEqual([]);
});

// The Report trail with the evidence slice, and an approved report (D211, D213). Made-up data.
test("report trail and approved report", async ({ page }) => {
  const errors = watchErrors(page);
  await chooseTheme(page, "light");
  const api = new FakeApi().signIn().use3dScan({ dims: [240, 240, 155], spacing: [1, 1, 1] });
  api.report = reportOf();
  api.patient = TEST_DETAILS;
  await api.install(page.context());
  await page.goto(`/analyses/${SCAN_ID}/report`);
  await settle(page);
  await page.getByRole("tab", { name: "Report trail" }).click();
  for (const name of [/^2\. Reference/, /^4\. Safety/, /^5\. Location/]) await page.getByRole("button", { name }).click();
  await page.getByRole("button", { name: /^It involves the frontal lobe/ }).click();
  await expect(page.getByRole("img", { name: /^Axial slice/ })).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0)); // the top bar stays at the top of the picture
  await page.screenshot({ path: path.join(OUT, "report-trail-light.png"), fullPage: true });

  await page.getByRole("tab", { name: "Report", exact: true }).click();
  await page.getByRole("button", { name: "Review and edit" }).click();
  await page.getByRole("button", { name: /^Edit: A tumor is outlined in the right/ }).click();
  await page.getByLabel("New sentence").fill("A tumor is outlined in the left hemisphere.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByLabel("New sentence")).toBeHidden();
  await page.getByRole("button", { name: "Done" }).click();
  await page.getByRole("button", { name: "Approve report" }).click();
  await page.getByLabel("Your name").fill("Dr. Example Reviewer");
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(page.getByTestId("review-status")).toHaveText(/^Reviewed and approved by/);
  await page.screenshot({ path: path.join(OUT, "report-approved-light.png"), fullPage: true });
  expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
});

// The upload page: 2D as it opens, and 3D with a chosen case folder (D192 to D194). Nothing is sent.
for (const theme of ["light", "dark"] as const) {
  test(`upload page, ${theme}`, async ({ page }, info) => {
    const errors = watchErrors(page);
    await chooseTheme(page, theme);
    await new FakeApi().signIn().install(page.context());
    // A window as tall as the page: a full-page picture would draw the pinned bar in its middle.
    await page.setViewportSize({ width: 1440, height: 1300 });
    await page.goto("/analyses/new");
    await settle(page);
    await expect(page.getByText("Drag one image here")).toBeVisible();
    await page.screenshot({ path: path.join(OUT, `new-analysis-${theme}.png`) });
    await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
    await page.getByLabel("Case folder").setInputFiles(writeCaseFolder(info.outputPath("case"), 24, 256));
    await expect(page.getByText(/^24 files, /)).toHaveCount(2);
    await page.mouse.move(5, 895);
    await page.screenshot({ path: path.join(OUT, `new-analysis-3d-${theme}.png`) });
    expect(errors, "no console errors (CSP refusals show up here)").toEqual([]);
  });
}
