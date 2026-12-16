import { expect, test, type Page } from "@playwright/test";

import { newSignedInAccount, signedInSharedAccount } from "./support/live";
import { dicomSlice, writeSeriesFolder } from "./support/synthetic-dicom";
import { greyPng, headPixels, headVolume, niftiGz } from "./support/synthetic-images";

// Uploading for real: browser, Caddy, API, encryption, worker. A synthetic series of about 80 MB in
// a folder, over a connection slowed down enough to see the progress bar move and to cancel.
// Creates two synthetic accounts and scans in the development database, so only when asked:
//   $env:E2E_LIVE="1"; npx playwright test e2e/live-upload.spec.ts
// (with the API, the worker, Caddy, Next.js and Mailpit running).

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

test("a DICOM folder is uploaded, cancelled, uploaded again and analysed", async ({ page }, info) => {
  test.setTimeout(240_000);
  const errors: string[] = [];
  const folder = writeSeriesFolder(info.outputPath("cd"), 40, 1024);
  await signedInSharedAccount(page);
  page.on("console", (message) => /Content Security Policy/i.test(message.text()) && errors.push(message.text()));

  await page.goto("/analyses/new");
  await page.getByLabel("Scan folder").setInputFiles(folder);
  await expect(page.getByText(/^40 files, 80\.0 MB$/)).toBeVisible();
  await limitUpload(page, 10 * MB);

  const bar = page.getByRole("progressbar", { name: "Uploading" });
  const percent = async () => Number(await bar.getAttribute("aria-valuenow"));

  // Cancel part of the way.
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect.poll(percent, { timeout: 60_000 }).toBeGreaterThan(20);
  await page.getByRole("button", { name: "Cancel upload" }).click();
  await expect(page.getByText("Upload cancelled.")).toBeVisible();

  // Send it again, all the way, and watch the bar.
  const accepted = page.waitForResponse((r) => r.url().endsWith("/scans") && r.status() === 202, {
    timeout: 120_000,
  });
  await page.getByRole("button", { name: "Upload scan" }).click();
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

  // The worker reads the browser's zip and analyses it.
  const address = (await accepted).headers()["location"]!; // "/scans/<id>"
  const scan = () =>
    page.evaluate(async (url) => (await (await fetch(url)).json()) as Record<string, unknown>, address);
  await expect.poll(async () => (await scan()).status, { timeout: 120_000 }).toBe("done");
  expect(await scan()).toMatchObject({ upload_format: "dicom_zip", input_type: "3d_volume", error: null });

  // The whole volume (160 MB unpacked) opens in the slice viewer.
  await expect(page.getByTestId("slice")).toHaveText(/^\d+ of 40$/, { timeout: 60_000 });
  expect(errors, "nothing refused by the CSP (the CI suite checks every console error)").toEqual([]);
});

test("a small DICOM series from upload to the slice viewer: the right way round", async ({ page }, info) => {
  test.setTimeout(120_000);
  // A size whose series the mock model gives a tumor on one side.
  const side = 32;
  const slices = 14;
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  await page.getByLabel("Scan folder").setInputFiles(writeSeriesFolder(info.outputPath("cd"), slices, side));
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect(page.getByTestId("slice")).toHaveText(new RegExp(`^\\d+ of ${slices}$`), { timeout: 60_000 });

  const id = new URL(page.url()).pathname.split("/").pop()!;
  const { facts } = await page.evaluate(async (path) => (await fetch(path)).json(), `/scans/${id}`);
  expect(["left", "right"], "no tumor on one side any more: choose another size").toContain(facts.hemisphere);

  // The outline is on the side the result names: the patient's left is on the screen's right.
  const across = await page.getByTestId("mask-layer").evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    let [sum, count] = [0, 0];
    for (let i = 0; i < canvas.width * canvas.height; i += 1) {
      if (data[i * 4 + 3] === 0) continue;
      sum += ((i % canvas.width) + 0.5) / canvas.width;
      count += 1;
    }
    return sum / count;
  });
  expect(across > 0.5 ? "left" : "right").toBe(facts.hemisphere);

  // The files are axial, with rows towards the patient's left and columns towards the back, so the
  // viewer must show them exactly as they are: the first slice rises along its rows from the top left.
  await page.getByTestId("viewport").focus();
  await page.keyboard.press("Home");
  await expect(page.getByTestId("slice")).toHaveText(`1 of ${slices}`);
  const greys = await page.getByTestId("image-layer").evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    return Array.from({ length: canvas.width * canvas.height }, (_, i) => data[i * 4]!);
  });
  const rising = greys.slice(0, side * 10);
  expect(rising).toEqual([...rising].sort((x, y) => x - y));
  expect(rising.at(-1)!).toBeGreaterThan(rising[0]!);
});

test("a NIfTI file without a recorded orientation claims no side", async ({ page }) => {
  test.setTimeout(120_000);
  // niftiGz writes both orientation codes as 0. A size the mock model gives a tumor.
  const dims = [40, 48, 20] as const;
  const spacing = [1, 1, 2.5] as const;
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  const buffer = niftiGz(headVolume({ dims, spacing }).image, dims, spacing);
  await page.getByLabel("Scan files").setInputFiles({ name: "head.nii.gz", mimeType: "", buffer });
  await page.getByRole("button", { name: "Upload scan" }).click();
  await expect(page.getByTestId("slice")).toHaveText(/^\d+ of 20$/, { timeout: 60_000 });

  const id = new URL(page.url()).pathname.split("/").pop()!;
  const { facts } = await page.evaluate(async (path) => (await fetch(path)).json(), `/scans/${id}`);
  expect(facts.mask_file, "no tumor any more: choose another size").not.toBeNull();
  expect(facts).toMatchObject({ hemisphere: "cannot_verify", regions: [] });
  expect(facts.volume_ml).toBeGreaterThan(0);
  await expect(page.getByText("This file does not record its orientation, so location cannot be verified.")).toBeVisible();
  await expect(page.getByTestId("mask-layer")).toBeVisible();
  await expect(page.getByTestId(/^letter-/)).toHaveCount(0);
});

test("a picture without contrast is rejected; another account cannot open the scan", async ({ page, browser }) => {
  test.setTimeout(120_000);
  await signedInSharedAccount(page);
  await page.goto("/analyses/new");
  const buffer = greyPng(new Uint8Array(64 * 64), 64, 64);
  await page.getByLabel("Scan files").setInputFiles({ name: "blank.png", mimeType: "", buffer });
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

test("2D scans from upload to viewer: a PNG and a single DICOM slice", async ({ page }) => {
  test.setTimeout(120_000);
  const errors: string[] = [];
  await signedInSharedAccount(page);
  // The development server logs one notice on every page about rendering per request, which is on
  // purpose here (D76). Anything else counts.
  page.on("console", (message) => {
    const notice = /encountered runtime data during prerendering/.test(message.text());
    if (message.type() === "error" && !notice) errors.push(message.text());
  });

  // Sizes whose synthetic picture the mock model calls a tumor, so the outline is checked too.
  const size = 288;
  const slice = 32;
  const uploads = [
    { name: "head.png", buffer: greyPng(headPixels(size), size, size) },
    { name: "slice.dcm", buffer: dicomSlice(0, slice) },
  ];
  for (const { name, buffer } of uploads) {
    await page.goto("/analyses/new");
    await page.getByLabel("Scan files").setInputFiles({ name, mimeType: "", buffer });
    await page.getByRole("button", { name: "Upload scan" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Analysis result" })).toBeVisible({ timeout: 60_000 });
    await expect(page.getByRole("region", { name: "Result" })).toContainText("Not a diagnosis");
    await expect(page.getByTestId("image-layer")).toBeVisible();

    const id = new URL(page.url()).pathname.split("/").pop()!;
    const { facts } = await page.evaluate(async (path) => (await fetch(path)).json(), `/scans/${id}`);
    expect(facts.mask_file, `${name} no longer gives a tumor: choose another size`).not.toBeNull();

    // The mock puts its tumor at 30, 50 or 70 % of the first axis (rows of a PNG, left-right of a
    // DICOM slice) and in the middle of the other. Swapped axes would show here.
    const centre = await page.getByTestId("mask-layer").evaluate((canvas) => {
      const { width, height } = canvas as HTMLCanvasElement;
      const { data } = (canvas as HTMLCanvasElement).getContext("2d")!.getImageData(0, 0, width, height);
      let [x, y, count] = [0, 0, 0];
      for (let i = 0; i < width * height; i += 1) {
        if (data[i * 4 + 3] === 0) continue;
        x += (i % width) / (width - 1);
        y += Math.floor(i / width) / (height - 1);
        count += 1;
      }
      return { x: x / count, y: y / count };
    });
    const [first, other] = name === "head.png" ? [centre.y, centre.x] : [centre.x, centre.y];
    expect(other).toBeCloseTo(0.5, 1);
    expect(Math.abs(first - 0.5), "left or right of the middle: these two are no pituitary tumors").toBeCloseTo(0.2, 1);

    const greys = await page.getByTestId("image-layer").evaluate((canvas) => {
      const { width, height } = canvas as HTMLCanvasElement;
      const { data } = (canvas as HTMLCanvasElement).getContext("2d")!.getImageData(0, 0, width, height);
      return Array.from({ length: width * height }, (_, i) => data[i * 4]!);
    });
    if (name === "head.png") {
      expect(greys).toEqual([...headPixels(size)]); // every pixel, unchanged
    } else {
      // Its values rise row by row and wrap once; the dark corner is the top left, as in the file.
      const firstRow = greys.slice(0, slice);
      expect(firstRow).toEqual([...firstRow].sort((a, b) => a - b));
      expect(greys[0]).toBe(0);
      expect(greys[slice * 4]!).toBeGreaterThan(firstRow.at(-1)!);
    }
  }
  expect(errors).toEqual([]);
});
