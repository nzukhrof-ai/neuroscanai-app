import { unzipSync } from "fflate";
import type { Page } from "@playwright/test";

import { dicomSlice, writeSeriesFolder } from "../support/synthetic-dicom";
import { greyPng, headPixels } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// The upload page in a real browser: the background thread really runs, under the real CSP (every
// test fails on a refusal in the console). The API is fake (D91); live-upload.spec.ts covers the
// real one.

/** Keeps the body of the last upload, which Playwright cannot see when it is a Blob. */
async function keepUploads(page: Page) {
  await page.addInitScript(() => {
    const send = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function (body) {
      (window as unknown as { lastUpload: unknown }).lastUpload = body;
      return send.call(this, body);
    };
  });
}

async function lastUpload(page: Page): Promise<Buffer> {
  const bytes = await page.evaluate(async () => {
    const blob = (window as unknown as { lastUpload: Blob }).lastUpload;
    return Array.from(new Uint8Array(await blob.arrayBuffer()));
  });
  return Buffer.from(bytes);
}

async function open(page: Page) {
  await page.goto("/analyses/new");
  await expect(page.getByRole("heading", { level: 1, name: "New analysis" })).toBeVisible();
}

const scan = { name: "scan.png", mimeType: "image/png", buffer: greyPng(headPixels(32), 32, 32) };
/** A finished upload opens the scan's own page. */
const onResultsPage = (page: Page) => expect(page).toHaveURL(/\/analyses\/[0-9a-f-]{36}$/);
const uploadButton = (page: Page) => page.getByRole("button", { name: "Upload scan" });

test("a 3D study: each folder is zipped in a background thread, without names, T1C first", async ({
  page,
  api,
}, info) => {
  api.signIn();
  api.scan.status = "queued";
  await keepUploads(page);
  await open(page);
  let threads = 0;
  page.on("worker", () => (threads += 1));

  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("T1C folder").setInputFiles(writeSeriesFolder(info.outputPath("t1c"), 5));
  await page.getByLabel("T2 folder").setInputFiles(writeSeriesFolder(info.outputPath("t2"), 5));
  await expect(page.getByText("DICOM series", { exact: true })).toHaveCount(2);
  await expect(page.getByText(/^5 files, /)).toHaveCount(2);
  await expect(page.getByText("1 other file will not be sent.")).toHaveCount(2);
  await page.getByRole("button", { name: "Upload study" }).click();
  await onResultsPage(page);

  expect(threads).toBe(2); // one zip for each series
  const zip = await lastUpload(page); // the T2, sent last
  const entries = unzipSync(zip);
  expect(Object.keys(entries)).toEqual([1, 2, 3, 4, 5].map((n) => `00000${n}.dcm`));
  for (const name of ["SYNTHETIC PATIENT", "SYNTHETIC_IM", "README"]) expect(zip.includes(name)).toBe(false);
  expect(api.count("POST /auth/refresh")).toBeGreaterThanOrEqual(1); // refreshed before sending
  const started = api.calls.indexOf("POST /scans/studies");
  expect(api.calls.indexOf("POST /auth/refresh")).toBeLessThan(started);
  expect(started).toBeLessThan(api.calls.indexOf(`PUT /scans/${api.scan.id}/sequences/t2`));
});

test("a 3D study without a T2: the T1C is sent, the analysis started, and the result says so", async ({
  page,
  api,
}, info) => {
  api.signIn().use3dStudy({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] }).useNoT2();
  await open(page);
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("T1C folder").setInputFiles(writeSeriesFolder(info.outputPath("t1c"), 5));
  await page.getByRole("checkbox", { name: "This examination has no T2" }).click();
  await expect(page.getByLabel("T2 folder")).toHaveCount(0);
  await page.getByRole("button", { name: "Upload study" }).click();
  await onResultsPage(page);
  expect(api.count(`POST /scans/${api.scan.id}/sequences/t2/missing`)).toBe(1);
  expect(api.count(`PUT /scans/${api.scan.id}/sequences/t2`)).toBe(0);
  await expect(page.getByText(api.scan.study!.t2_warning!)).toBeVisible();
  await expect(page.getByText(api.scan.analyzer!.location_note!)).toBeVisible();
  await expect(page.getByText(api.scan.uncertain!, { exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: /Axial slice/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "T2", exact: true })).toHaveCount(0);
});

test("2D takes one PNG or JPEG: a DICOM file is pointed to the 3D study before anything is sent", async ({
  page,
  api,
}) => {
  api.signIn();
  await open(page);
  await expect(page.getByText("Drag one image here")).toBeVisible();
  await expect(page.getByRole("button", { name: "Choose folder" })).toHaveCount(0);
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: "Choose file", exact: true }).click();
  expect((await chooser).isMultiple()).toBe(false);
  await (await chooser).setFiles({ name: "slice.dcm", mimeType: "", buffer: dicomSlice(0) });
  await expect(page.getByRole("main").getByRole("alert")).toHaveText(
    "For 2D, upload a PNG or JPEG. DICOM scans go under 3D study.",
  );
  expect(api.count("POST /scans")).toBe(0);

  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await expect(page.getByRole("button", { name: "Choose files" })).toHaveCount(2);
  await expect(page.getByRole("button", { name: "Choose folder" })).toHaveCount(2);
});

test("one file is dropped on the page and sent unchanged", async ({ page, api }) => {
  api.signIn();
  api.scan.status = "queued";
  await keepUploads(page);
  await open(page);
  const data = await page.evaluateHandle((bytes) => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([new Uint8Array(bytes)], "scan.png"));
    return transfer;
  }, [...scan.buffer]);
  await page.getByTestId("drop-zone").dispatchEvent("drop", { dataTransfer: data });
  await expect(page.getByText("scan.png")).toBeVisible();
  await uploadButton(page).click();
  await onResultsPage(page);
  expect((await lastUpload(page)).equals(scan.buffer)).toBe(true);
});

test("a wrong file is refused before anything is sent", async ({ page, api }) => {
  api.signIn();
  api.scan.status = "queued";
  await open(page);
  await page.getByLabel("Scan file").setInputFiles({ ...scan, buffer: Buffer.from("not a scan") });
  await expect(page.getByRole("main").getByRole("alert")).toContainText("This file type is not supported.");
  expect(api.count("POST /scans")).toBe(0);
});

test("leaving during an upload asks first: link, Back and closing the tab", async ({ page, api }) => {
  api.signIn();
  api.scan.status = "queued";
  let answer = () => {};
  api.holdUploads = new Promise((resolve) => (answer = resolve));
  await page.goto("/");
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "New analysis" }).click();
  await page.getByLabel("Scan file").setInputFiles(scan);
  await uploadButton(page).click();
  await expect.poll(() => api.count("POST /scans")).toBe(1);

  const dialog = page.getByRole("dialog", { name: "Leave and stop the upload?" });
  const stay = dialog.getByRole("button", { name: "Stay on this page" });
  await page.getByRole("link", { name: "History" }).click();
  await stay.click();
  await page.evaluate(() => history.back());
  await stay.click();
  await expect(page).toHaveURL(/\/analyses\/new$/);

  const question = page.waitForEvent("dialog");
  await page.evaluate(() => void setTimeout(() => location.reload()));
  const native = await question;
  expect(native.type()).toBe("beforeunload");
  await native.dismiss();

  // Still running after all that: the answer arrives.
  answer();
  await onResultsPage(page);
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "History" }).click(); // nothing to lose any more
  await expect(page).toHaveURL(/\/history$/);
});

test("Leave goes where the user was going, by link and by Back", async ({ page, api }) => {
  api.signIn();
  api.scan.status = "queued";
  api.holdUploads = new Promise(() => {});
  await page.goto("/benchmarks");
  for (const way of ["link", "back"]) {
    await page.getByRole("link", { name: "New analysis" }).click();
    await page.getByLabel("Scan file").setInputFiles(scan);
    await uploadButton(page).click();
    await expect(page.getByText("Uploading").or(page.getByText(/Waiting for the server/))).toBeVisible();
    if (way === "link") await page.getByRole("link", { name: "Benchmarks" }).click();
    else await page.evaluate(() => history.back());
    await page.getByRole("button", { name: "Leave", exact: true }).click();
    await expect(page).toHaveURL(/\/benchmarks$/);
  }
});
