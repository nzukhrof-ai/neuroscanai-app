import { defineConfig } from "@playwright/test";

// "npm run dev:fake": the real frontend with live reload on made-up data (e2e/dev/fake.dev.ts), for
// UI work without the backend. Development only: CI and the other configurations do not use it.
const URL = "http://127.0.0.1:3000";

export default defineConfig({
  testDir: "e2e/dev",
  testMatch: "fake.dev.ts",
  outputDir: "test-results/dev",
  reporter: "line",
  timeout: 0, // open until the window is closed
  use: {
    baseURL: URL,
    channel: "chrome", // the installed Chrome: no browser is downloaded
    headless: false,
    viewport: null, // the size of the window
    colorScheme: null, // light or dark as the computer is set
    trace: "off",
  },
  webServer: {
    command: "npm run dev",
    url: `${URL}/privacy`,
    reuseExistingServer: true, // a server that already runs is used, and left running
    timeout: 120_000,
    env: { NEXT_TELEMETRY_DISABLED: "1" },
  },
});
