import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { unzipSync, zipSync } from "fflate";
import type { Page } from "@playwright/test";

import { dicomSlice, TEST_PATIENT, writeCaseFolder, writeSeriesFolder } from "../support/synthetic-dicom";
import { greyPng, headPixels, niftiGz } from "../support/synthetic-images";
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
const uploadButton = (page: Page) => page.getByRole("button", { name: "Analyse scan" });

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
  await page.getByRole("button", { name: "Analyse scan" }).click();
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

/** A folder with small synthetic NIfTI files of these names, and a table. */
function writeCase(folder: string, names: string[]): string {
  mkdirSync(folder, { recursive: true });
  const volume = niftiGz(new Uint8Array(8), [2, 2, 2]);
  for (const name of names) writeFileSync(path.join(folder, `${name}.nii.gz`), volume);
  writeFileSync(path.join(folder, "cases.csv"), "case,note");
  return folder;
}

test("a case folder fills both boxes by file name, and the study is sent", async ({ page, api }, info) => {
  api.signIn();
  api.scan.status = "queued";
  await open(page);
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await expect(page.getByRole("checkbox")).toHaveCount(0); // the T2 is required (D193)
  const t1c = page.getByRole("region", { name: "T1C (T1 with contrast)" });
  const t2 = page.getByRole("region", { name: "T2", exact: true });
  const upload = page.getByRole("button", { name: "Analyse scan" });

  await page.getByLabel("Case folder").setInputFiles(writeCase(info.outputPath("no-t2"), ["a-t1c", "a-t2f"]));
  await expect(t1c.getByText("a-t1c.nii.gz")).toBeVisible();
  await expect(t2.getByRole("alert")).toHaveText("This folder has no T2 file. Choose the T2 file yourself.");
  await expect(upload).toBeDisabled();

  await page.getByLabel("Case folder").setInputFiles(writeCase(info.outputPath("b"), ["b-seg", "b-t1c", "b-t1n", "b-t2f", "b-t2w"]));
  await expect(t1c.getByText("b-t1c.nii.gz")).toBeVisible();
  await expect(t2.getByText("b-t2w.nii.gz")).toBeVisible();
  await upload.click();
  await onResultsPage(page);
  expect(api.count(`PUT /scans/${api.scan.id}/sequences/t2`)).toBe(1);
});

test("a folder in one box: the file is found by name, or picked from a list", async ({ page, api }, info) => {
  api.signIn();
  await open(page);
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("T1C folder").setInputFiles(writeCase(info.outputPath("named"), ["a-t1c", "a-t2w", "a-seg"]));
  await expect(page.getByRole("region", { name: "T1C (T1 with contrast)" }).getByText("a-t1c.nii.gz")).toBeVisible();
  await page.getByLabel("T2 folder").setInputFiles(writeCase(info.outputPath("unnamed"), ["first", "second"]));
  await expect(page.getByText("No file name here says T2. Pick the T2 file.")).toBeVisible();
  const list = page.getByRole("list", { name: "Files to pick the T2 from" });
  await expect(list.getByRole("button")).toHaveCount(2); // the table is not offered
  await list.getByRole("button", { name: /second\.nii\.gz/ }).click();
  await expect(page.getByRole("region", { name: "T2", exact: true }).getByText("second.nii.gz")).toBeVisible();
  await expect(page.getByRole("button", { name: "Analyse scan" })).toBeEnabled();
});

test("the result of a study without a T2 says so", async ({ page, api }) => {
  // The page does not offer it (D193); the API still takes such a study, and older ones exist.
  api.signIn().use3dStudy({ dims: [40, 48, 26], spacing: [4.5, 4.5, 7] }).useNoT2();
  await page.goto(`/analyses/${api.scan.id}`);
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
  await expect(page.getByText("scan.png", { exact: true })).toBeVisible();
  await expect(page.getByTestId("chosen")).toContainText("scan.png");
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
  await page.goto("/settings");
  for (const way of ["link", "back"]) {
    await page.getByRole("link", { name: "New analysis" }).click();
    await page.getByLabel("Scan file").setInputFiles(scan);
    await uploadButton(page).click();
    await expect(page.getByText("Uploading").or(page.getByText(/Waiting for the server/))).toBeVisible();
    if (way === "link") await page.getByRole("link", { name: "Settings", exact: true }).click();
    else await page.evaluate(() => history.back());
    await page.getByRole("button", { name: "Leave", exact: true }).click();
    await expect(page).toHaveURL(/\/settings$/);
  }
});

test("patient details: filled in from the DICOM files, checked, and sent apart from the scan (D207)", async ({
  page,
  api,
}, info) => {
  api.signIn();
  api.scan.status = "queued";
  await keepUploads(page);
  await open(page);
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page
    .getByLabel("Case folder")
    .setInputFiles(writeCaseFolder(info.outputPath("case"), 3, 16, 3, TEST_PATIENT));
  await expect(page.getByLabel("Patient name")).toHaveValue("Test Patient 001");
  await expect(page.getByLabel("Exam date")).toHaveValue("2026-12-20");
  await expect(page.getByText(/^Filled in from the DICOM file/)).toBeVisible();
  await page.getByLabel("Age in years").fill("46");
  await page.getByLabel("Clinical indication").fill("Made-up headache");
  await page.getByRole("button", { name: "Analyse scan" }).click();
  await onResultsPage(page);

  const call = `PUT /scans/${api.scan.id}/patient-details`;
  expect(api.bodies.filter((entry) => entry.call === call).map((entry) => entry.body)).toEqual([
    {
      name: "Test Patient 001",
      patient_id: "TEST-0001",
      age: 46,
      sex: "female",
      referring_doctor: "Dr. Example",
      indication: "Made-up headache",
      exam_date: "2026-12-20",
    },
  ]);
  expect(api.calls.indexOf(call)).toBeGreaterThan(api.calls.indexOf(`PUT /scans/${api.scan.id}/sequences/t2`));
});

test("patient details inside a .zip are found too; when saving fails, the scan is kept", async ({
  page,
  api,
  consoleErrors,
}) => {
  api.signIn();
  // The fake has no image for this scan: a finished one would ask for it and get two 404s.
  api.scan.status = "queued";
  api.refusePatient = { status: 429, detail: "Too many changes." };
  await open(page);
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  for (const [box, sequence] of [["T1C", "T1C"], ["T2", "T2"]] as const) {
    const zip = zipSync({ "a.dcm": dicomSlice(0, 16, sequence, TEST_PATIENT), "b.dcm": dicomSlice(1, 16, sequence) });
    await page
      .getByLabel(`${box} files`)
      .setInputFiles({ name: `${box}.zip`, mimeType: "application/zip", buffer: Buffer.from(zip) });
  }
  await expect(page.getByLabel("Patient ID")).toHaveValue("TEST-0001");
  await page.getByRole("button", { name: "Analyse scan" }).click();
  await expect(page.getByText(/^The scan was uploaded, but the patient details were not saved\./)).toBeVisible();
  // The browser logs the refused answer; that one is expected here.
  expect(consoleErrors.splice(0).filter((error) => !/status of 429/.test(error))).toEqual([]);
  api.refusePatient = null;
  await page.getByRole("button", { name: "Try again" }).click();
  await onResultsPage(page);
  expect(api.patient?.name).toBe("Test Patient 001");
  expect(api.count("POST /scans/studies")).toBe(1);
});
