import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

import { zipSync } from "fflate";

import { SCAN_ID } from "../support/fake-api";
import { dicomSlice } from "../support/synthetic-dicom";
import { greyPng, headPixels } from "../support/synthetic-images";
import { expect, test } from "./fixtures";

// An upload with several series (D227): the whole examination is sent, the page lists its series,
// and the study goes on with the two that were chosen. Made-up slices, fake API.

const HEAD = { dims: [40, 48, 26], spacing: [4.5, 4.5, 7] } as const;
const preview = () => greyPng(headPixels(160), 160, 160);

/** A disc like a hospital's: folders with numbers, which do not say what is in them. */
function writeDisc(folder: string): string {
  for (const [name, sequence] of [["SE000001", "T1C"], ["SE000002", "T2"]] as const) {
    mkdirSync(path.join(folder, name), { recursive: true });
    for (let i = 0; i < 4; i += 1) writeFileSync(path.join(folder, name, `IM${i}`), dicomSlice(i, 16, sequence));
  }
  return folder;
}

test("a whole examination: one upload, then the T1C and the T2 from a list", async ({ page, api, consoleErrors }, info) => {
  api.signIn().use3dStudy({ dims: [...HEAD.dims], spacing: [...HEAD.spacing] }).useSeries(preview());
  await page.goto("/analyses/new");
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("Case folder").setInputFiles(writeDisc(info.outputPath("disc")));
  await expect(page.getByRole("region", { name: "Whole examination" }).getByText(/^8 files, /)).toBeVisible();
  await page.getByRole("button", { name: "Analyse scan" }).click();

  await expect(page.getByRole("heading", { level: 1, name: "Choose series" })).toBeVisible();
  expect(api.count("POST /scans/studies/examination")).toBe(1);
  await expect(page.getByRole("list", { name: "Series" }).getByRole("listitem")).toHaveCount(6);
  const picture = page.getByRole("img", { name: "Middle slice of AX T1 POST GAD" });
  await expect(picture).toBeVisible(); // under the real CSP
  expect(await picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(160);
  await expect(page.getByText("Cannot be analysed: Slices are missing, duplicated or unevenly spaced")).toBeVisible();
  await expect(page.getByText("SYNTHETIC")).toHaveCount(0);

  const go = page.getByRole("button", { name: "Continue with these series" });
  await expect(go).toBeDisabled();
  await page.getByRole("button", { name: "Use AX T1 POST GAD as T1C" }).click();
  await page.getByRole("button", { name: "Use SAG T2 FSE as T2" }).click();
  await go.click();
  await expect(page.getByRole("main").getByRole("alert")).toHaveText(
    "These two series are on different grids. Choose a T1C and T2 from the same examination.",
  );
  expect(consoleErrors.splice(0)).toEqual([expect.stringMatching(/status of 409/)]); // the refusal
  await page.getByRole("button", { name: "Use AX T2 FSE as T2" }).click();
  await go.click();
  await expect(page.getByRole("heading", { level: 1, name: "Choose series" })).toHaveCount(0);
  expect(api.seriesChosen).toEqual({ t1c: 3, t2: 4 });
  await expect(page.getByRole("link", { name: "Open report" })).toBeVisible(); // written by itself (D229)
  await expect(page.getByRole("img", { name: /^T1C, Axial slice .*, with the outline of the tumor core/ })).toBeVisible();
});

test("the zip of an examination goes the same way, and the keyboard is enough", async ({ page, api }, info) => {
  // The choice finishes the scan, and its page then asks for the image and the outline: the fake needs both.
  api.signIn().use3dStudy({ dims: [...HEAD.dims], spacing: [...HEAD.spacing] }).useSeries(preview());
  const slices = Object.fromEntries([0, 1, 2].map((i) => [`IM${i}`, new Uint8Array(dicomSlice(i))]));
  const file = info.outputPath("examination.zip");
  writeFileSync(file, zipSync(slices));
  await page.goto("/analyses/new");
  await page.getByRole("radio", { name: "3D study (T1C + T2)" }).click();
  await page.getByLabel("Examination zip").setInputFiles(file);
  await expect(page.getByRole("region", { name: "Whole examination" }).getByText("examination.zip")).toBeVisible();
  await page.getByRole("button", { name: "Analyse scan" }).click();

  for (const name of ["Use AX T1 PRE as T1C", "Use AX T2 FSE as T2", "Continue with these series"]) {
    await page.getByRole("button", { name }).focus();
    await page.keyboard.press("Enter");
  }
  await expect.poll(() => api.seriesChosen).toEqual({ t1c: 2, t2: 4 });
  await expect(page.getByRole("img", { name: /^T1C, Axial slice .*, with the outline of the tumor core/ })).toBeVisible();
});

test("a study that waits for the choice can be deleted", async ({ page, api }) => {
  api.signIn().useSeries(preview());
  await page.goto(`/analyses/${SCAN_ID}`);
  await page.getByRole("button", { name: "Delete scan" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Delete scan" }).click();
  await expect(page).toHaveURL(/\/history$/);
});
