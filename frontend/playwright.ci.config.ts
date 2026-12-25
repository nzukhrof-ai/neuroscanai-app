import { defineConfig, devices } from "@playwright/test";

// The browser suite for CI (D91): the real Next.js production server, and a fake API inside
// the tests (e2e/support/fake-api.ts), so no database, Redis or Caddy is needed. Plain HTTP on
// 127.0.0.1: browsers count loopback as a secure context, so the Secure and __Host- cookies,
// the clipboard and the CSP behave as on https://localhost:8443.
//   npm run build && npm run e2e
const PORT = 3100;

export default defineConfig({
  testDir: "e2e/app",
  outputDir: "test-results/ci",
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  fullyParallel: true,
  // Two, as in CI, also on a laptop. With half the cores (4 on the 4-core laptop) Firefox sometimes
  // took 6 seconds to deliver one click while every core was busy, and the report test ran out of its
  // 5 seconds for "click, CSRF token, POST, open the page" (D129).
  workers: 2,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  timeout: 30_000,
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "off",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
    // The report page and the frame around it also in Firefox, and on a touch screen (Playwright can
    // imitate a phone only in Chromium).
    {
      name: "firefox",
      testMatch: /(report|report-review|frame)\.spec\.ts$/,
      use: { ...devices["Desktop Firefox"], viewport: { width: 1440, height: 900 } },
    },
    {
      name: "touch",
      testMatch: /(report|report-review)\.spec\.ts$/,
      use: { ...devices["Pixel 7"] },
    },
  ],
  webServer: {
    command: `npx next start --hostname 127.0.0.1 --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/privacy`,
    reuseExistingServer: !process.env.CI,
    timeout: 60_000,
    env: { NEXT_TELEMETRY_DISABLED: "1" },
  },
});
