import { expect, test, type Page } from "@playwright/test";

import { newSignedInAccount } from "./support/live";
import { writeSeriesFolder } from "./support/synthetic-dicom";

// Uploading for real: browser, Caddy, API, encryption, worker. A synthetic series of about 80 MB in
// a folder, over a connection slowed down enough to see the progress bar move and to cancel.
// Creates a synthetic account and scans in the development database, so only when asked:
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
  await newSignedInAccount(page);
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
        return page.getByText("Scan uploaded").isVisible();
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
  expect(errors, "nothing refused by the CSP (the CI suite checks every console error)").toEqual([]);
});
