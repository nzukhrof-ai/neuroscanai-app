import { expect, test, type Page } from "@playwright/test";

import { analyseStudy, chooseCase, newSignedInAccount, signedInSharedAccount, STUDY_TIMEOUT } from "./support/live";
import { writeCaseFolder } from "./support/synthetic-dicom";
import { greyPng, headPixels, headStudy, headVolume, niftiGz } from "./support/synthetic-images";

// Uploading for real: browser, Caddy, API, encryption, worker with the real models. A synthetic case
// folder with two series of about 80 MB, over a connection slowed down enough to see the progress bar
// move and to cancel. The scans are drawn, so what the models say about them means nothing: these
// tests check the way through the app, not a tumor type. Where the outline lies is checked in e2e/app.
// Creates two synthetic accounts and scans in the development database, so only when asked:
//   $env:E2E_LIVE="1"; npx playwright test e2e/live-upload.spec.ts
// (with the API, the worker, Caddy, Next.js and Mailpit running). Two studies go through the real 3D
// models, so on a CPU it takes several minutes.

test.skip(!process.env.E2E_LIVE, "live check: set E2E_LIVE=1 to run against the real API");

const MB = 1024 * 1024;

async function limitUpload(page: Page, bytesPerSecond: number) {
  const session = await page.context().newCDPSession(page);
  await session.send("Network.enable");
  await session.send("Network.emulateNetworkConditions", {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: bytesPerSecond,
  });
}

test("a case folder is uploaded, cancelled, uploaded again and read by the worker", async ({ page }, info) => {
  test.setTimeout(300_000);
  const errors: string[] = [];
  // The T2 has one slice less, so the worker refuses the pair: it must read all of both files to know,
  // and the models are not kept busy with a scan of this size.
  const folder = writeCaseFolder(info.outputPath("case"), 40, 1024, 39);
  await signedInSharedAccount(page);
  page.on("console", (message) => /Content Security Policy/i.test(message.text()) && errors.push(message.text()));

  await chooseCase(page, folder);
  await expect(page.getByRole("region", { name: "T1C (T1 with contrast)" }).getByText("Folder: T1C")).toBeVisible();
  await expect(page.getByText(/^40 files, 80\.0 MB$/)).toBeVisible();
  await expect(page.getByRole("region", { name: "T2", exact: true }).getByText("Folder: T2")).toBeVisible();
  await limitUpload(page, 10 * MB);

  const bar = page.getByRole("progressbar", { name: "Uploading the T1C" });
  const percent = async () => Number(await bar.getAttribute("aria-valuenow"));

  // Cancel part of the way.
  await page.getByRole("button", { name: "Upload study" }).click();
  await expect.poll(async () => ((await bar.isVisible()) ? percent() : 0), { timeout: 60_000 }).toBeGreaterThan(20);
  await page.getByRole("button", { name: "Cancel upload" }).click();
  await expect(page.getByText("Upload cancelled.")).toBeVisible();

  // Send it again, all the way, and watch the bar.
  const accepted = page.waitForResponse((r) => r.url().endsWith("/scans/studies") && r.status() === 202, {
    timeout: 120_000,
  });
  await page.getByRole("button", { name: "Upload study" }).click();
  const seen = new Set<number>();
  await expect
    .poll(
      async () => {
        if (await bar.isVisible()) seen.add(await percent().catch(() => 0));
        return /\/analyses\/[0-9a-f-]{36}$/.test(page.url());
      },
      { timeout: 120_000, intervals: [200] },
    )
    .toBe(true);
  expect(seen.size, "the bar moved in steps").toBeGreaterThan(5);

  await expect(page.getByRole("heading", { level: 1, name: "Scan not accepted" })).toBeVisible({ timeout: 120_000 });
  await expect(page.getByText(/The T1C and T2 are not on the same voxel grid/).first()).toBeVisible();
  const address = (await accepted).headers()["location"]!; // "/scans/<id>"
  const scan = await page.evaluate(async (url) => (await fetch(url)).json(), address);
  expect(scan).toMatchObject({ status: "rejected", upload_format: "dicom_zip" });
  expect(errors, "nothing refused by the CSP (the CI suite checks every console error)").toEqual([]);
});

test("a small DICOM study from upload to the slice viewer: the right way round", async ({ page }, info) => {
  test.setTimeout(STUDY_TIMEOUT + 120_000);
  const side = 32;
  const slices = 14;
  await signedInSharedAccount(page);
  await chooseCase(page, writeCaseFolder(info.outputPath("case"), slices, side));
  const id = await analyseStudy(page);
  await expect(page.getByTestId("slice")).toHaveText(/^\d+ of 14$/, { timeout: 60_000 });
  const scan = await page.evaluate(async (path) => (await fetch(path)).json(), `/scans/${id}`);
  expect(scan).toMatchObject({ status: "done", upload_format: "dicom_zip", input_type: "3d_volume", error: null });
  // Both files record the same patient and examination, and the drawn head is not on the atlas grid.
  expect(scan.study).toMatchObject({ sequences: ["t1c", "t2"], match_warning: null, t2_warning: null });
  expect(scan.facts).toMatchObject({ hemisphere: "cannot_verify", regions: [] });

  // The files are axial, with rows towards the patient's left and columns towards the back, so the
  // viewer must show them exactly as they are: the first slice rises along its rows from the top left.
  await page.getByTestId("viewport").focus();
  await page.keyboard.press("Home");
  await expect(page.getByTestId("slice")).toHaveText("1 of 14");
  const greys = () =>
    page.getByTestId("image-layer").evaluate((element) => {
      const canvas = element as HTMLCanvasElement;
      const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
      return Array.from({ length: canvas.width * canvas.height }, (_, i) => data[i * 4]!);
    });
  const rising = (await greys()).slice(0, side * 10);
  expect(rising).toEqual([...rising].sort((x, y) => x - y));
  expect(rising.at(-1)!).toBeGreaterThan(rising[0]!);

  // The T2 went into its own box: in it the same rows fall.
  await page.getByRole("button", { name: "T2", exact: true }).click();
  await expect(page.getByRole("img", { name: /^T2, / })).toBeVisible();
  await expect.poll(async () => {
    const falling = (await greys()).slice(0, side * 10);
    return falling[0]! > falling.at(-1)!;
  }).toBe(true);
});

test("NIfTI files without a recorded orientation claim no side", async ({ page }) => {
  test.setTimeout(STUDY_TIMEOUT + 120_000);
  // niftiGz writes both orientation codes as 0.
  const dims = [40, 48, 20] as const;
  const spacing = [1, 1, 2.5] as const;
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  const { image } = headVolume({ dims, spacing });
  const { t2 } = headStudy({ dims, spacing });
  for (const [box, volume] of [["T1C", image], ["T2", t2]] as const) {
    const file = { name: `head_${box}.nii.gz`, mimeType: "", buffer: niftiGz(volume, dims, spacing) };
    await page.getByLabel(`${box} files`).setInputFiles(file);
  }
  const id = await analyseStudy(page);
  await expect(page.getByTestId("slice")).toHaveText(/^\d+ of 20$/, { timeout: 60_000 });

  const scan = await page.evaluate(async (path) => (await fetch(path)).json(), `/scans/${id}`);
  expect(scan.facts).toMatchObject({ hemisphere: "cannot_verify", regions: [] });
  await expect(page.getByText("This file does not record its orientation, so location cannot be verified.")).toBeVisible();
  await expect(page.getByText(scan.study.match_warning)).toBeVisible(); // NIfTI records no patient
  await expect(page.getByTestId(/^letter-/)).toHaveCount(0);
});

test("a picture without contrast is rejected; another account cannot open the scan", async ({ page, browser }) => {
  test.setTimeout(120_000);
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  const buffer = greyPng(new Uint8Array(64 * 64), 64, 64);
  await page.getByLabel("Scan file").setInputFiles({ name: "blank.png", mimeType: "", buffer });
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Scan not accepted" })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("We could not confirm this is a brain MRI.", { exact: false })).toBeVisible();
  const { pathname } = new URL(page.url());
  const id = pathname.split("/").pop()!;

  const context = await browser.newContext();
  const stranger = await context.newPage();
  await newSignedInAccount(stranger);
  await stranger.goto(pathname);
  await expect(stranger.getByRole("heading", { level: 1, name: "Scan not found" })).toBeVisible();
  const statuses = await stranger.evaluate(
    async (scan) => Promise.all(["", "/image", "/mask"].map(async (end) => (await fetch(`/scans/${scan}${end}`)).status)),
    id,
  );
  expect(statuses).toEqual([404, 404, 404]);
  await context.close();
});

test("a 2D image from upload to viewer: a PNG", async ({ page }) => {
  test.setTimeout(120_000);
  const errors: string[] = [];
  await signedInSharedAccount(page);
  // The development server logs one notice on every page about rendering per request, which is on
  // purpose here (D76). Anything else counts.
  page.on("console", (message) => {
    const notice = /encountered runtime data during prerendering/.test(message.text());
    if (message.type() === "error" && !notice) errors.push(message.text());
  });

  const size = 288;
  await page.goto("/analyses/new");
  const buffer = greyPng(headPixels(size), size, size);
  await page.getByLabel("Scan file").setInputFiles({ name: "head.png", mimeType: "", buffer });
  await page.getByRole("button", { name: "Upload scan" }).click();
  // The real gatekeeper may or may not take a drawn head for a brain MRI. The page shows it either way (D156).
  const ended = page.getByRole("heading", { level: 1, name: /^(Analysis result|Scan not accepted)$/ });
  await expect(ended).toBeVisible({ timeout: 120_000 });
  await expect(page.getByTestId("image-layer")).toBeVisible();

  const greys = await page.getByTestId("image-layer").evaluate((canvas) => {
    const { width, height } = canvas as HTMLCanvasElement;
    const { data } = (canvas as HTMLCanvasElement).getContext("2d")!.getImageData(0, 0, width, height);
    return Array.from({ length: width * height }, (_, i) => data[i * 4]!);
  });
  expect(greys).toEqual([...headPixels(size)]); // every pixel, unchanged
  expect(errors).toEqual([]);
});
