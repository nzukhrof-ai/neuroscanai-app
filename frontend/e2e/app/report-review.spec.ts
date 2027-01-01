import { readFileSync } from "node:fs";

import type { Page } from "@playwright/test";

import { SCAN_ID } from "../support/fake-api";
import { DRAFT_BANNER, NO_WRITER, NOT_REVIEWED, reportOf, reviewOf, TEST_DETAILS, trail2d } from "../support/synthetic-report";
import { expect, test } from "./fixtures";

// The Report trail, editing and approving (D211 to D215), with made-up data against the fake API.

const PAGE = `/analyses/${SCAN_ID}/report`;
const SIZE = { dims: [40, 48, 20], spacing: [1, 1, 2.5] } as const;
const EDITS = `POST /scans/${SCAN_ID}/report/edits`;
const DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required.";
/** Never on a clinical page (owner's rule). */
const BANNED =
  /res-?net|conv-?next|u-?net\b|dense-?net|llama|ollama|chroma|cgvm|nomic|gate2|cls4|seg2d|mock-|rag-report|torch|monai/i;

const article = (page: Page) => page.getByRole("article", { name: "Report" });
const status = (page: Page) => page.getByTestId("review-status");
const step = (page: Page, name: RegExp) => page.getByRole("button", { name });

/** The text and every attribute a user can meet. */
async function expectNoModelNames(page: Page) {
  const shown = await page.locator("main").evaluate((main) =>
    [
      (main as HTMLElement).innerText,
      ...[...main.querySelectorAll("[title],[aria-label],[alt]")].flatMap((e) =>
        ["title", "aria-label", "alt"].map((name) => e.getAttribute(name) ?? ""),
      ),
    ].join("\n"),
  );
  expect(shown.length).toBeGreaterThan(100);
  expect(shown.match(BANNED)?.[0]).toBeUndefined();
}

test.beforeEach(({ api }) => {
  api.signIn();
  api.use3dScan(SIZE);
  api.report = reportOf();
});

async function expectSixCards(page: Page) {
  const trail = page.getByRole("region", { name: "Report trail" });
  const cards = trail.getByRole("heading").getByRole("button");
  await expect(cards).toHaveCount(6);
  for (let i = 0; i < 6; i++) {
    await expect(cards.nth(i)).toHaveAccessibleName(new RegExp(`^${i + 1}[.] `));
    await expect(cards.nth(i)).toHaveAttribute("aria-expanded", String(i === 0));
  }
}

test("the trail opens step by step, with the evidence slice, and names no model", async ({ page }) => {
  await page.goto(PAGE);
  await expect(article(page)).toBeVisible();
  await expectNoModelNames(page);
  await page.getByRole("tab", { name: "Report trail" }).click();

  await expectSixCards(page);
  await expect(page.getByText("never the image.")).toBeVisible(); // step 1 is open
  await expect(page.getByText("Also measured, not given to the report writer")).toBeVisible();
  for (const name of [/^2\. Reference/, /^3\. First/, /^4\. Safety/, /^5\. Location/, /^6\. Final/]) {
    await step(page, name).click();
  }
  const passage = page.getByRole("listitem").filter({ hasText: "Made-up review of brain tumors on MRI" });
  await expect(passage).toContainText("Used for this background sentence");
  await expect(passage).toContainText("Typically, gliomas show heterogeneous enhancement.");
  await expect(page.getByRole("listitem").filter({ hasText: "Made-up guide" })).toContainText("Not used");
  await expect(page.getByText("Removed: It describes details of the image")).toBeVisible();

  const wrong = page.getByRole("button", { name: /^A tumor is outlined in the right hemisphere\./ });
  await wrong.click();
  await expect(page.getByText("97% of the tumor is left of the midline, 3% right of it.")).toBeVisible();
  const slice = page.getByRole("img", { name: /^Axial slice \d+ of 20 with the tumor outline and the area/ });
  await expect(slice).toBeVisible();
  await expect(page.getByText("No part of the measured tumor is in the blue area.")).toBeVisible();
  // The outline is on the patient's left, the coloured area on the right (screen left).
  const sides = await slice.evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
    const cyan: number[] = [];
    const blue: number[] = [];
    for (let i = 0; i < canvas.width * canvas.height; i += 1) {
      const [r, g, b] = [data[i * 4]!, data[i * 4 + 1]!, data[i * 4 + 2]!];
      const x = (i % canvas.width) / canvas.width;
      if (r === 34 && g === 211 && b === 238) cyan.push(x);
      else if (b - r > 25) blue.push(x);
    }
    const mean = (xs: number[]) => xs.reduce((a, c) => a + c, 0) / xs.length;
    return { cyan: mean(cyan), blue: mean(blue) };
  });
  expect(sides.cyan).toBeGreaterThan(0.55);
  expect(sides.blue).toBeLessThan(0.45);

  await expect(page.getByText("No sentence was changed.")).toBeVisible();
  await expectNoModelNames(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
});

test("a 2D report says what is shown, step by step", async ({ page, api }) => {
  api.trail = trail2d();
  await page.goto(PAGE);
  await page.getByRole("tab", { name: "Report trail" }).click();
  await expectSixCards(page);
  await step(page, /^2[.] Reference/).click();
  await step(page, /^3[.] First draft Skipped/).click();
  await step(page, /^4[.] Safety filter Skipped/).click();
  await expect(page.getByText("No reference passages were recorded for this report.")).toBeVisible();
  await expect(page.getByText(NO_WRITER, { exact: true })).toHaveCount(1);
  await expect(page.getByText("There was no usable draft to filter.")).toBeVisible();
  await step(page, /^5\. Location/).click();
  await expect(
    page.getByText("Location is checked on 3D scans; this 2D image shows type and outline."),
  ).toBeVisible();
});

test("edit a sentence, read the warning, save anyway, approve, and edit again", async ({ page, api }) => {
  api.patient = TEST_DETAILS;
  await page.goto(PAGE);
  await expect(status(page)).toHaveText(NOT_REVIEWED);
  await expect(page.getByText(DRAFT_BANNER)).toBeVisible();
  await page.getByRole("button", { name: "Review and edit" }).click();

  // The doubtful ones come first, with their reason.
  const first = page.getByRole("region", { name: "Look at these first" });
  await expect(first.getByRole("listitem")).toHaveCount(2);
  await expect(first).toContainText("The outline is mostly in the left hemisphere (97%).");

  await first.getByRole("button", { name: "Edit: A tumor is outlined in the right hemisphere." }).click();
  const box = page.getByLabel("New sentence");
  await box.fill("The tumor is in the right frontal lobe.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText(/^This sentence does not match the measured tumor: /)).toBeVisible();
  expect(api.trail.final.history).toHaveLength(0); // nothing is saved yet

  await box.fill("The tumor is a meningioma.");
  await expect(page.getByText(/does not match the measured tumor/)).toBeHidden();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("This sentence names meningioma, but the result is glioma.")).toBeVisible();

  await box.fill("The tumor is in the right parietal lobe.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("button", { name: "Save anyway" }).click();
  await expect(box).toBeHidden();
  await expect(first).toContainText("The tumor is in the right parietal lobe.");
  expect(api.count(EDITS)).toBe(4);
  expect(api.trail.final.history[0]!.warnings).toHaveLength(1);

  await first.getByRole("button", { name: /^Edit: The tumor is in the right parietal/ }).click();
  await box.fill("The tumor is in the left frontal lobe.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(first.getByRole("listitem")).toHaveCount(1);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(article(page)).toContainText("The tumor is in the left frontal lobe.");
  await expect(article(page)).not.toContainText(/edited by/i); // only in the trail and the audit log (D236)

  await page.getByRole("button", { name: "Approve report" }).click();
  const dialog = page.getByRole("dialog", { name: "Approve report" });
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect(dialog.getByText("Enter your name.")).toBeVisible();
  await dialog.getByLabel("Your name").fill("Dr. Example Reviewer");
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect(status(page)).toHaveText(/^Reviewed and approved by Dr\. Example Reviewer on /);
  await expect(page.getByRole("button", { name: "Approve report" })).toBeHidden();
  await expect(page.getByText(DRAFT_BANNER)).toBeHidden();
  await expect(article(page)).toContainText(DISCLAIMER);

  const saving = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const pdf = readFileSync(await (await saving).path()).toString("latin1");
  expect(pdf).toContain("Reviewed and approved by Dr. Example Reviewer on ");

  // The history is in the trail, and a further change ends the approval.
  await page.getByRole("tab", { name: "Report trail" }).click();
  await step(page, /^6\. Final/).click();
  await expect(page.getByText(/^Saved after this warning: /)).toBeVisible();
  await expect(page.getByText("Before: A tumor is outlined in the right hemisphere.")).toBeVisible();
  await expectNoModelNames(page);
  await page.getByRole("tab", { name: "Report", exact: true }).click();
  await page.getByRole("button", { name: "Review and edit" }).click();
  await page.getByRole("button", { name: "Remove: It involves the frontal lobe." }).click();
  await expect(status(page)).toHaveText(NOT_REVIEWED);
  await page.getByRole("button", { name: "Put back: It involves the frontal lobe." }).click();
  await expect(page.getByRole("region", { name: "Removed sentences" })).toBeHidden();
  await page.getByRole("button", { name: "Approve report" }).click();
  await expect(dialog.getByLabel("Your name")).toHaveValue("Dr. Example Reviewer"); // filled in
});

test("an edit against the analysis asks before approving, and both answers are in the trail (D247)", async ({ page, api }) => {
  api.patient = TEST_DETAILS;
  await page.goto(PAGE);
  await page.getByRole("button", { name: "Review and edit" }).click();
  const first = page.getByRole("region", { name: "Look at these first" });
  await first.getByRole("button", { name: "Edit: A tumor is outlined in the right hemisphere." }).click();
  await page.getByLabel("New sentence").fill("The tumor is a meningioma.");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("button", { name: "Save anyway" }).click();
  await page.getByRole("button", { name: "Done" }).click();

  const dialog = page.getByRole("dialog", { name: "Approve report" });
  const question = dialog.getByText(
    "Your edit names meningioma; the analysis found glioma (61%, uncertain). Approve anyway?",
  );
  async function approve() {
    await page.getByRole("button", { name: "Approve report" }).click();
    await dialog.getByLabel("Your name").fill("Dr. Example Reviewer");
    await dialog.getByRole("button", { name: "Approve" }).click();
    await expect(question).toBeVisible();
  }
  await approve();
  await dialog.getByRole("button", { name: "Go back" }).click();
  await expect(dialog).toBeHidden();
  await expect(status(page)).toHaveText(NOT_REVIEWED);

  await approve();
  await dialog.getByRole("button", { name: "Approve anyway" }).click();
  await expect(status(page)).toHaveText(/^Reviewed and approved by /);

  await page.getByRole("tab", { name: "Report trail" }).click();
  await step(page, /^6\. Final/).click();
  await expect(page.getByText(/^Choice: /)).toHaveText(["Choice: Went back", "Choice: Approved anyway"]);
});

test("a report without the patient's name and ID is not approved until they are added (D224)", async ({ page }) => {
  await page.goto(PAGE);
  await expect(article(page).getByText("Not provided")).toHaveCount(7); // six rows and the clinical indication
  await page.getByRole("button", { name: "Approve report" }).click();
  const dialog = page.getByRole("dialog", { name: "Approve report" });
  await expect(dialog.getByRole("alert")).toHaveText("Add the patient's name and ID before approving.");
  await expect(dialog.getByLabel("Your name")).toHaveCount(0);
  await dialog.getByRole("button", { name: "Edit patient details" }).click();
  const form = page.getByRole("dialog", { name: "Edit patient details" });
  await form.getByLabel("Patient name").fill("Test Patient 001");
  await form.getByLabel("Patient ID").fill("TEST-0001");
  await form.getByRole("button", { name: "Save" }).click();
  await expect(article(page)).toContainText("TEST-0001");
  await expect(article(page).getByText("Not provided")).toHaveCount(5); // age and sex stay optional

  await page.getByRole("button", { name: "Approve report" }).click();
  await dialog.getByLabel("Your name").fill("Dr. Example Reviewer");
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect(status(page)).toHaveText(/^Reviewed and approved by Dr\. Example Reviewer on /);
});

test("other roles read the report without the trail, editing or approval", async ({ page, api }) => {
  api.report = reportOf({ review: reviewOf({ can_review: false }) });
  await page.goto(PAGE);
  await expect(article(page)).toBeVisible();
  await expect(status(page)).toHaveText(NOT_REVIEWED);
  await expect(page.getByRole("tab")).toHaveCount(0);
  for (const name of ["Review and edit", "Approve report"]) {
    await expect(page.getByRole("button", { name })).toHaveCount(0);
  }
});
